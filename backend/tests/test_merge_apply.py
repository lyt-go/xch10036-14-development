"""工点归并申请与处置清单业务测试。

覆盖需求条目：
1. 腐蚀监测把多条维修工点交给维修方案共同办理的入口（归并申请 + 处置清单）。
2. 工点与申请建立关联；归并结果落到维修待办后承办人只领取本桥实际选中的范围。
3. 另一构件已经签收的安排不必等同桥缺件。
4. 东端 C11 由甲签领，C12 补报范围部分重叠；甲乙均获准接管新增段，
   但重叠段不能同时发给双方。
5. 甲已为重叠段办材料领用；甲授权截止后允许完成已承诺的用料核销；
   乙具有新的独立开工权。
6. 提交办理后可查明：领过的材料实际由哪位办完、乙可否直接从新单确认施工。
7. 旧工点的用料事实不可擦除；西支座 C13 可继续独立复核。
8. 旧工点事实仍可追查；端部办理中断后重试不能增加第二份可执行安排。
9. 维修端提交有权执行的一组工点，核对谁还要补录跨段的完工证据。

运行方式：
    cd backend
"""

from __future__ import annotations

import os
import sys
import tempfile

# 使用临时文件数据库替代 :memory:，确保所有连接看到同一数据
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
tmpdir = tempfile.mkdtemp(prefix="test_merge_db_")
os.environ["WORKBENCH_DB"] = os.path.join(tmpdir, "workbench.sqlite3")

from app.store import store
from app.services.merge_apply import MergeApplyService
from app.services.disposal_list import DisposalListService
from app.services.merge_domain import submit_execution, trace_apply

BRIDGE = "珠江跨海大桥"


def _make_apply(apply_no: str, workpoints: str = "CORR-004,CORR-005,CORR-006",
                plan: str = "REPA-004", bridge: str = BRIDGE) -> dict:
    service = MergeApplyService()
    entry, missing = service.create_entry({
        "申请编号": apply_no, "对应桥梁": bridge, "归并工点": workpoints,
        "目标方案": plan, "申请人": "孙技师", "调度员": "王调度",
        "申请日期": "2026-09-06", "备注说明": "测试归并申请",
    })
    assert entry is not None, f"登记归并申请失败: {missing}"
    return entry


def _list_of(apply_no: str, component: str) -> dict | None:
    for row in store.rows("disposal_list"):
        if row.get("对应申请") == apply_no and row.get("构件编号") == component:
            return row
    return None


def _lists_of(apply_no: str) -> list[dict]:
    return [r for r in store.rows("disposal_list") if r.get("对应申请") == apply_no]


# ===== 归并入口与落入待办 =====

class TestMergeLanding:
    """归并申请提交、落入维修待办、幂等重试。"""

    def test_submit_merge_links_workpoints_and_plan(self):
        """提交归并后，工点与申请建立关联，申请与目标方案建立关联。"""
        apply = _make_apply("MERGE-T1")
        service = MergeApplyService()
        entry, msg = service.run_action(apply["id"], "提交归并")
        assert entry is not None and entry["status"] == "已归并", f"提交归并失败: {msg}"

        refs = store.get_cross_refs("merge_apply", apply["id"])
        wp_refs = [r for r in refs["incoming"] if r["ref_type"] == "workpoint_to_apply"]
        assert len(wp_refs) == 3, f"三个腐蚀工点应与申请关联, got {wp_refs}"
        plan_refs = [r for r in refs["outgoing"] if r["ref_type"] == "apply_to_plan"]
        assert len(plan_refs) == 1, f"申请应与目标维修方案关联, got {plan_refs}"

    def test_land_generates_component_lists_with_overlap(self):
        """落入待办按构件生成处置清单；同段补报识别为重叠段，C13 独立。"""
        apply = _make_apply("MERGE-T2")
        service = MergeApplyService()
        service.run_action(apply["id"], "提交归并")
        entry, msg = service.run_action(apply["id"], "落入待办")
        assert entry is not None and entry["status"] == "已落待办", f"落入待办失败: {msg}"

        lists = _lists_of("MERGE-T2")
        assert len(lists) == 3, f"应按构件生成3份清单, got {len(lists)}"
        assert {r["构件编号"] for r in lists} == {"C11", "C12", "C13"}
        assert all(r["status"] == "待签收" for r in lists)

        c11 = _list_of("MERGE-T2", "C11")
        c12 = _list_of("MERGE-T2", "C12")
        c13 = _list_of("MERGE-T2", "C13")
        # 清单与旧工点建立关联，事实可追查
        refs11 = store.get_cross_refs("disposal_list", c11["id"])
        assert any(r["ref_type"] == "list_to_workpoint" for r in refs11["outgoing"])
        # C11 与 C12（补报）互为重叠段
        overlap11 = {r["id"] for r in refs11["outgoing"] if r["ref_type"] == "segment_overlap"}
        assert overlap11 == {c12["id"]}
        refs12 = store.get_cross_refs("disposal_list", c12["id"])
        overlap12 = {r["id"] for r in refs12["outgoing"] if r["ref_type"] == "segment_overlap"}
        assert overlap12 == {c11["id"]}
        # C13 不参与重叠
        refs13 = store.get_cross_refs("disposal_list", c13["id"])
        assert not [r for r in refs13["outgoing"] if r["ref_type"] == "segment_overlap"]

    def test_land_requires_submit_first(self):
        """未提交归并不能直接落入待办。"""
        apply = _make_apply("MERGE-T3")
        service = MergeApplyService()
        entry, msg = service.run_action(apply["id"], "落入待办")
        assert entry is None and "提交归并" in msg

    def test_land_retry_is_idempotent(self):
        """端部办理中断后重试不能增加第二份可执行安排。"""
        apply = _make_apply("MERGE-T4")
        service = MergeApplyService()
        service.run_action(apply["id"], "提交归并")
        entry, msg = service.run_action(apply["id"], "落入待办")
        assert entry is not None and entry["status"] == "已落待办"
        first = _lists_of("MERGE-T4")
        assert len(first) == 3
        first_nos = sorted(r["清单编号"] for r in first)

        retry, msg = service.run_action(apply["id"], "落入待办")
        assert retry is not None, "重试应成功返回"
        assert "未新增" in msg, f"重试不应新增可执行安排: {msg}"
        second = _lists_of("MERGE-T4")
        assert len(second) == 3, "重试后清单数量不变"
        assert sorted(r["清单编号"] for r in second) == first_nos

    def test_second_bridge_apply_independent(self):
        """另一座桥的归并申请独立落入待办。"""
        service = MergeApplyService()
        entry, msg = service.run_action(2, "提交归并")  # 种子 MERGE-002 黄河大桥
        assert entry is not None, f"提交归并失败: {msg}"
        entry, msg = service.run_action(2, "落入待办")
        assert entry is not None, f"落入待办失败: {msg}"
        lists = _lists_of("MERGE-002")
        assert len(lists) == 1
        assert lists[0]["对应桥梁"] == "黄河大桥"
        assert lists[0]["status"] == "待签收"


# ===== 东端 C11/C12 甲乙重叠段办理 =====

class TestEastEndOverlapSaga:
    """东端 C11 甲签领、C12 补报重叠、授权截止与乙独立开工的完整链路。"""

    def test_full_saga(self):
        apply_service = MergeApplyService()
        disposal = DisposalListService()

        # 1. 提交归并：工点与申请建立关联
        entry, msg = apply_service.run_action(1, "提交归并")  # 种子 MERGE-001
        assert entry is not None and entry["status"] == "已归并", f"提交归并失败: {msg}"

        # 2. 归并结果落到维修待办
        entry, msg = apply_service.run_action(1, "落入待办")
        assert entry is not None and entry["status"] == "已落待办", f"落入待办失败: {msg}"
        c11 = _list_of("MERGE-001", "C11")
        c12 = _list_of("MERGE-001", "C12")
        c13 = _list_of("MERGE-001", "C13")
        assert c11 and c12 and c13

        # 3. 调度员确认：C11 归甲，C12 甲乙均获准接管新增段，C13 归乙
        e, m = disposal.dispatch(c11["id"], "甲")
        assert e is not None, m
        e, m = disposal.dispatch(c12["id"], "甲,乙")
        assert e is not None, m
        e, m = disposal.dispatch(c13["id"], "乙")
        assert e is not None, m

        # 4. 承办人只领取本桥实际选中的范围
        e, m = disposal.claim(c11["id"], "甲", "长江公路大桥")
        assert e is None and "本桥" in m, f"跨桥领取应被拒绝: {m}"
        # 未获调度授权者不能签领
        e, m = disposal.claim(c11["id"], "乙", BRIDGE)
        assert e is None and "授权" in m, f"未获授权签领应被拒绝: {m}"

        # 5. 东端 C11 的一段由甲签领
        e, m = disposal.claim(c11["id"], "甲", BRIDGE)
        assert e is not None and e["status"] == "已签收", f"甲签领C11失败: {m}"

        # 6. 另一构件已经签收的安排不必等同桥缺件
        trace, _ = trace_apply(1)
        assert set(trace["桥缺件"]) == {c12["清单编号"], c13["清单编号"]}, \
            f"C11已签收不应再计入桥缺件: {trace['桥缺件']}"

        # 7. 重叠段不能同时发给双方：甲持 C11 期间乙不能签 C12
        e, m = disposal.claim(c12["id"], "乙", BRIDGE)
        assert e is None and "重叠段" in m, f"重叠段同时发双方应被拒绝: {m}"

        # 8. 甲已经为重叠段办了材料领用
        e, m = disposal.requisition(c11["id"], "甲", "环氧富锌底漆5L")
        assert e is not None and "环氧富锌底漆5L" in e["用料登记"], f"材料领用失败: {m}"

        # 9. 甲的授权截止：不能再登记新用料、不能开工
        e, m = disposal.expire(c11["id"], "甲")
        assert e is not None and e["授权状态"] == "已截止", f"授权截止失败: {m}"
        e, m = disposal.requisition(c11["id"], "甲", "聚氨酯面漆2L")
        assert e is None and "授权已截止" in m, f"截止后登记新用料应被拒绝: {m}"
        e, m = disposal.start(c11["id"], "甲")
        assert e is None and "授权已截止" in m, f"截止后开工应被拒绝: {m}"

        # 10. 但允许完成已承诺的用料核销
        e, m = disposal.writeoff(c11["id"], "甲")
        assert e is not None and e["status"] == "已核销" and e["核销人"] == "甲", \
            f"授权截止后已承诺用料核销应被允许: {m}"

        # 11. 乙具有新的独立开工权
        e, m = disposal.claim(c12["id"], "乙", BRIDGE)
        assert e is not None and e["status"] == "已签收", f"乙签领C12失败: {m}"
        e, m = disposal.start(c12["id"], "乙")
        assert e is not None and e["status"] == "施工中", f"乙独立开工失败: {m}"

        # 12. 提交办理后：领过的材料实际由甲办完、乙可直接从新单确认施工
        trace, _ = trace_apply(1)
        by_comp = {item["构件编号"]: item for item in trace["lists"]}
        assert by_comp["C11"]["用料办结人"] == "甲", "C11 领过的材料应由甲办完"
        assert by_comp["C11"]["用料登记"] == "环氧富锌底漆5L", "旧工点用料事实仍可追查"
        assert by_comp["C12"]["承办人"] == "乙"
        assert by_comp["C12"]["可直接确认施工"] is True, "乙应可直接从新单确认施工"
        assert by_comp["C11"]["可直接确认施工"] is False, "甲授权已截止不能直接施工"

        # 13. 旧工点的用料事实不可擦除
        e, m = disposal.requisition(c11["id"], "甲", "试图追加面漆3L")
        assert e is None and "不可擦除" in m, f"已核销清单再登记用料应被拒绝: {m}"
        c11_after = store.find("disposal_list", c11["id"])
        assert c11_after["用料登记"] == "环氧富锌底漆5L", "用料事实不得被改写"

        # 14. 西支座 C13 可继续独立复核
        e, m = disposal.claim(c13["id"], "乙", BRIDGE)
        assert e is not None, f"乙签领C13失败: {m}"
        e, m = disposal.start(c13["id"], "乙")
        assert e is not None, f"C13开工失败: {m}"
        e, m = disposal.requisition(c13["id"], "乙", "环氧云铁中间漆3L")
        assert e is not None, f"C13用料登记失败: {m}"
        e, m = disposal.writeoff(c13["id"], "乙")
        assert e is not None, f"C13核销失败: {m}"
        e, m = disposal.review(c13["id"], "质检员周")
        assert e is not None and e["status"] == "已复核" and e["复核人"] == "质检员周", \
            f"C13独立复核失败: {m}"

        # 15. 维修端提交有权执行的一组工点，核对谁还要补录跨段的完工证据
        result, msg = submit_execution(4)  # REPA-004
        assert result is not None, msg
        submitted = {s["构件编号"] for s in result["submitted"]}
        assert "C12" in submitted, "乙授权有效且施工中，应在有权执行的一组工点内"
        assert "C11" not in submitted, "甲授权已截止，不应在有权执行的一组工点内"
        missing = {item["构件编号"] for item in result["evidence_missing"]}
        assert "C11" in missing, "C11 跨段已核销但未补录完工证据"
        assert "C12" in missing, "C12 跨段施工中但未补录完工证据"
        assert "C13" not in missing, "C13 非跨段，不需补录跨段完工证据"

        # 16. 补录跨段完工证据后核对通过
        e, m = disposal.add_evidence(c11["id"], "甲", "C11-C12重叠段完工影像IMG-101")
        assert e is not None, f"甲补录完工证据失败: {m}"
        e, m = disposal.add_evidence(c12["id"], "乙", "C12新增段完工影像IMG-102")
        assert e is not None, f"乙补录完工证据失败: {m}"
        result, msg = submit_execution(4)
        assert result["evidence_missing"] == [], \
            f"补录后不应再有缺跨段完工证据的清单: {result['evidence_missing']}"


# ===== 模块通用行为 =====

class TestMergeModuleSurface:
    """新模块在通用资源层的登记、查询与动作约束。"""

    def test_services_registered(self):
        from app.services import service_for
        assert isinstance(service_for("merge_apply"), MergeApplyService)
        assert isinstance(service_for("disposal_list"), DisposalListService)

    def test_merge_apply_required_fields(self):
        service = MergeApplyService()
        entry, missing = service.create_entry({"申请编号": "MERGE-X"})
        assert entry is None
        assert "对应桥梁" in missing and "归并工点" in missing and "目标方案" in missing

    def test_disposal_list_generic_action_rejected(self):
        """处置清单的带参数流转不经过通用动作机。"""
        service = DisposalListService()
        entry, msg = service.run_action(1, "签收清单")
        assert entry is None and "不属于" in msg

    def test_trace_unknown_apply(self):
        result, msg = trace_apply(9999)
        assert result is None and "不存在" in msg

    def test_submit_execution_unknown_plan(self):
        result, msg = submit_execution(9999)
        assert result is None and "不存在" in msg
