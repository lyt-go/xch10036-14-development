"""工点归并跨模块领域逻辑：腐蚀工点 → 归并申请 → 维修待办（处置清单）。

业务规则：
- 提交归并后，工点（腐蚀记录）与申请建立关联，申请与目标维修方案建立关联。
- 落入维修待办时按构件生成可核销的处置清单；生成幂等，中断重试不会新增第二份
  可执行安排。
- 同一方位段内，补报工点与已有工点视为重叠段，自动建立 segment_overlap 关联，
  供签收时校验“重叠段不能同时发给双方”。
- 追溯视图回答：领过的材料实际由哪位办完、乙可否直接从新单确认施工、本桥还有
  哪些构件未签收（桥缺件）。
- 维修端提交有权执行的一组工点，并核对谁还要补录跨段的完工证据。
"""
from __future__ import annotations

import re
from itertools import combinations
from typing import Any

from app.store import store

COMPONENT_RE = re.compile(r"(C\d+)")


def _workpoint_nos(apply_entry: dict[str, Any]) -> list[str]:
    """归并工点字段里的腐蚀记录编号列表。"""
    raw = str(apply_entry.get("归并工点") or "")
    return [no.strip() for no in re.split(r"[,，;；\s]+", raw) if no.strip()]


def _component_of(position: str) -> str:
    """从检测部位提取构件编号，如“东端C11节段”→ C11。"""
    match = COMPONENT_RE.search(position or "")
    return match.group(1) if match else ""


def _location_prefix(position: str) -> str:
    """构件所在的方位段，如“东端C11节段”→ 东端；用于识别同段重叠。"""
    match = COMPONENT_RE.search(position or "")
    if match:
        return (position or "")[:match.start()].strip()
    return (position or "").strip()


def _find_workpoint(record_no: str) -> dict[str, Any] | None:
    return store.find_by_field("corrosion_monitor", "记录编号", record_no)


def on_merge_submitted(entry: dict[str, Any]):
    """提交归并：工点与申请建立关联，申请与目标维修方案建立关联。"""
    for no in _workpoint_nos(entry):
        wp = _find_workpoint(no)
        if wp:
            store.add_cross_ref("corrosion_monitor", wp["id"], "merge_apply",
                                entry["id"], "workpoint_to_apply")
    plan = store.find_by_field("repair_plan", "方案编号", entry.get("目标方案", ""))
    if plan:
        store.add_cross_ref("merge_apply", entry["id"], "repair_plan",
                            plan["id"], "apply_to_plan")


def generate_disposal_lists(apply_entry: dict[str, Any]) -> list[dict[str, Any]]:
    """按构件生成处置清单（幂等）。

    已存在的 (对应申请, 构件编号) 组合直接跳过，因此办理中断后重试只会补齐
    缺失的清单，不会增加第二份可执行安排。返回本次新生成的清单。
    调用方须持有覆盖 merge_apply 与 disposal_list 的事务。
    """
    rows = store.rows("disposal_list")
    apply_no = apply_entry["申请编号"]
    existing = {(r.get("对应申请"), r.get("构件编号")) for r in rows}
    suffix = str(apply_no).split("-")[-1]
    created: list[dict[str, Any]] = []
    for no in _workpoint_nos(apply_entry):
        wp = _find_workpoint(no)
        if wp is None:
            continue
        component = _component_of(wp.get("检测部位", "")) or no
        if (apply_no, component) in existing:
            continue
        row = {
            "id": max((int(r.get("id", 0)) for r in rows), default=0) + 1,
            "清单编号": f"LIST-{suffix}-{component}",
            "对应申请": apply_no,
            "对应桥梁": apply_entry.get("对应桥梁", ""),
            "构件编号": component,
            "处置内容": f"{wp.get('检测部位', '')}腐蚀处置：除锈+防腐涂层重涂",
            "获准承办": "",
            "承办人": "",
            "授权状态": "未授权",
            "用料登记": "",
            "核销人": "",
            "复核人": "",
            "完工证据": "",
            "备注说明": f"由{apply_no}归并落入维修待办",
            "status": "待签收",
            "pending": True,
            "abnormal": False,
        }
        rows.append(row)
        created.append(row)
        existing.add((apply_no, component))
    _link_lists(apply_entry)
    return created


def _link_lists(apply_entry: dict[str, Any]):
    """建立清单→工点关联，并识别同方位段的补报重叠段（双向 segment_overlap）。"""
    apply_no = apply_entry["申请编号"]
    comp_wp: dict[str, dict[str, Any]] = {}
    comp_pos: dict[str, str] = {}
    for no in _workpoint_nos(apply_entry):
        wp = _find_workpoint(no)
        if wp is None:
            continue
        component = _component_of(wp.get("检测部位", "")) or no
        comp_wp[component] = wp
        comp_pos[component] = wp.get("检测部位", "")
    lists = [r for r in store.rows("disposal_list") if r.get("对应申请") == apply_no]
    for row in lists:
        wp = comp_wp.get(row.get("构件编号", ""))
        if wp:
            store.add_cross_ref("disposal_list", row["id"], "corrosion_monitor",
                                wp["id"], "list_to_workpoint")
    for first, second in combinations(lists, 2):
        pos_a = comp_pos.get(first.get("构件编号", ""), "")
        pos_b = comp_pos.get(second.get("构件编号", ""), "")
        if not pos_a or not pos_b:
            continue
        if _location_prefix(pos_a) != _location_prefix(pos_b):
            continue
        if "补报" not in pos_a and "补报" not in pos_b:
            continue
        store.add_cross_ref("disposal_list", first["id"], "disposal_list",
                            second["id"], "segment_overlap")
        store.add_cross_ref("disposal_list", second["id"], "disposal_list",
                            first["id"], "segment_overlap")


def overlap_peer_ids(list_id: int) -> list[int]:
    """与本清单存在重叠段的清单 id（关联按双向写入，查出向即可）。"""
    refs = store.get_cross_refs("disposal_list", list_id)
    return [r["id"] for r in refs["outgoing"] if r["ref_type"] == "segment_overlap"]


def is_cross_segment(list_id: int) -> bool:
    """该清单是否处于跨段（重叠段）关系中。"""
    return bool(overlap_peer_ids(list_id))


def trace_apply(apply_id: int) -> tuple[dict[str, Any] | None, str]:
    """归并办理追溯：用料由谁办完、乙可否直接从新单确认施工、桥缺件。"""
    apply_entry = store.find("merge_apply", apply_id)
    if apply_entry is None:
        return None, f"归并申请 {apply_id} 不存在或已归档"
    apply_no = apply_entry["申请编号"]
    lists = [r for r in store.rows("disposal_list") if r.get("对应申请") == apply_no]
    items = []
    for row in sorted(lists, key=lambda r: r["id"]):
        undertaker = row.get("承办人") or ""
        items.append({
            "清单编号": row.get("清单编号"),
            "构件编号": row.get("构件编号"),
            "对应桥梁": row.get("对应桥梁"),
            "status": row.get("status"),
            "承办人": undertaker,
            "授权状态": row.get("授权状态"),
            "用料登记": row.get("用料登记"),
            "用料办结人": row.get("核销人") or None,
            "复核人": row.get("复核人") or None,
            "完工证据": row.get("完工证据") or "",
            "跨段重叠": is_cross_segment(row["id"]),
            "可直接确认施工": bool(undertaker)
            and row.get("授权状态") == "有效"
            and row.get("status") in ("已签收", "施工中"),
        })
    refs = store.get_cross_refs("merge_apply", apply_id)
    workpoints = [r for r in refs["incoming"] if r["ref_type"] == "workpoint_to_apply"]
    plans = [r for r in refs["outgoing"] if r["ref_type"] == "apply_to_plan"]
    return {
        "apply": apply_entry,
        "lists": items,
        "桥缺件": [row["清单编号"] for row in lists if row.get("status") == "待签收"],
        "workpoints": workpoints,
        "plans": plans,
    }, "追溯完成"


def submit_execution(plan_id: int) -> tuple[dict[str, Any] | None, str]:
    """维修端提交有权执行的一组工点，并核对谁还要补录跨段的完工证据。"""
    plan = store.find("repair_plan", plan_id)
    if plan is None:
        return None, f"维修方案 {plan_id} 不存在或已归档"
    plan_no = plan.get("方案编号", "")
    applies = [a for a in store.rows("merge_apply") if a.get("目标方案") == plan_no]
    apply_nos = {a["申请编号"] for a in applies}
    lists = [r for r in store.rows("disposal_list") if r.get("对应申请") in apply_nos]
    submitted = [
        {
            "清单编号": row.get("清单编号"),
            "构件编号": row.get("构件编号"),
            "承办人": row.get("承办人"),
            "status": row.get("status"),
        }
        for row in sorted(lists, key=lambda r: r["id"])
        if row.get("承办人")
        and row.get("授权状态") == "有效"
        and row.get("status") in ("已签收", "施工中")
    ]
    evidence_missing = [
        {
            "清单编号": row.get("清单编号"),
            "构件编号": row.get("构件编号"),
            "承办人": row.get("承办人") or "未指派",
        }
        for row in sorted(lists, key=lambda r: r["id"])
        if is_cross_segment(row["id"])
        and row.get("status") in ("已签收", "施工中", "已核销")
        and not str(row.get("完工证据") or "").strip()
    ]
    return {
        "plan": plan,
        "submitted": submitted,
        "evidence_missing": evidence_missing,
    }, "维修端提交核对完成"
