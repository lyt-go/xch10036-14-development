"""处置清单领域服务：按构件可核销的处置清单。

清单由归并申请落入维修待办时按构件生成。签收、用料、核销、复核均带
承办人/复核人参数，经专属接口进入；通用动作机不承载这些流转。

业务规则：
- 承办人只领取本桥实际选中的范围；重叠段不能同时发给双方。
- 授权截止后不能再签收新清单、不能再登记新用料、不能开工，
  但允许完成已承诺的用料核销。
- 旧工点的用料事实不可擦除：已核销/已复核的清单不能再登记用料，
  用料登记只追加、不改写。
"""
from __future__ import annotations

from app.services.base import BaseModuleService
from app.services.merge_domain import overlap_peer_ids
from app.store import store


class DisposalListService(BaseModuleService):
    MODULE = "disposal_list"
    ENTITY = "处置清单"
    OPERATION_TERM = "提交核销"
    ACTION_HOLD = None
    LIST_FIELDS = ["清单编号", "对应申请", "对应桥梁", "构件编号", "处置内容", "获准承办",
                   "承办人", "授权状态", "用料登记", "核销人", "复核人", "完工证据", "备注说明"]
    REQUIRED_FIELDS = ["清单编号", "对应申请", "构件编号"]
    STATUS_ORDER = ["待签收", "已签收", "施工中", "已核销", "已复核"]
    ACTION_RULES: dict[str, str] = {}
    NEGATIVE_ACTIONS = []

    # ===== 调度 =====

    def dispatch(self, list_id: int, undertakers: str):
        """调度员确认获准接管的承办人（如“甲,乙”）。"""
        with store.edit(self.MODULE):
            entry = store.find(self.MODULE, list_id)
            if entry is None:
                return None, f"{self.ENTITY} {list_id} 不存在或已归档"
            if entry["status"] != "待签收":
                return None, "清单已签收，无法调整授权"
            names = [n.strip() for n in str(undertakers or "").replace("，", ",").split(",") if n.strip()]
            if not names:
                return None, "获准承办不能为空"
            entry["获准承办"] = ",".join(names)
            return entry, f"{entry['清单编号']}获准承办：{entry['获准承办']}"

    # ===== 承办 =====

    def claim(self, list_id: int, undertaker: str, bridge: str):
        """承办人签领本桥实际选中的范围；重叠段不能同时发给双方。"""
        with store.edit(self.MODULE):
            entry = store.find(self.MODULE, list_id)
            if entry is None:
                return None, f"{self.ENTITY} {list_id} 不存在或已归档"
            if entry["status"] != "待签收":
                return None, "清单已签收，不能重复领取"
            if bridge != entry.get("对应桥梁"):
                return None, "承办人只能领取本桥实际选中的范围"
            allowed = [n for n in str(entry.get("获准承办") or "").split(",") if n]
            if allowed and undertaker not in allowed:
                return None, f"{undertaker}未获调度授权接管该构件"
            for peer_id in overlap_peer_ids(list_id):
                peer = store.find(self.MODULE, peer_id)
                if (peer and peer.get("承办人") and peer["承办人"] != undertaker
                        and peer.get("授权状态") == "有效"
                        and peer.get("status") in ("已签收", "施工中")):
                    return None, f"重叠段不能同时发给双方：{peer['清单编号']}已由{peer['承办人']}签领"
            entry["承办人"] = undertaker
            entry["授权状态"] = "有效"
            entry["status"] = "已签收"
            entry["pending"] = True
            return entry, f"{undertaker}已签领{entry['清单编号']}"

    def requisition(self, list_id: int, undertaker: str, material: str):
        """材料领用：用料事实只追加、不改写；已核销的旧工点不可再登记。"""
        with store.edit(self.MODULE):
            entry = store.find(self.MODULE, list_id)
            if entry is None:
                return None, f"{self.ENTITY} {list_id} 不存在或已归档"
            if entry["status"] in ("已核销", "已复核"):
                return None, "旧工点的用料事实不可擦除，已核销清单不能再登记用料"
            if entry.get("承办人") != undertaker:
                return None, "仅本清单承办人可登记用料"
            if entry.get("授权状态") != "有效":
                return None, "授权已截止，不能再登记新的用料"
            if entry["status"] not in ("已签收", "施工中"):
                return None, "清单尚未签收，不能登记用料"
            material = str(material or "").strip()
            if not material:
                return None, "用料内容不能为空"
            existing = str(entry.get("用料登记") or "")
            entry["用料登记"] = f"{existing}；{material}" if existing else material
            return entry, f"{undertaker}已登记用料：{material}"

    def expire(self, list_id: int, undertaker: str):
        """授权截止：承办人不再能签收/开工/登记新用料。"""
        with store.edit(self.MODULE):
            entry = store.find(self.MODULE, list_id)
            if entry is None:
                return None, f"{self.ENTITY} {list_id} 不存在或已归档"
            if entry.get("承办人") != undertaker:
                return None, "仅本清单承办人的授权可截止"
            if entry.get("授权状态") != "有效":
                return None, "授权已截止或未曾授权"
            entry["授权状态"] = "已截止"
            return entry, f"{undertaker}在{entry['清单编号']}的授权已截止"

    def writeoff(self, list_id: int, undertaker: str):
        """用料核销：授权已截止仍允许完成已承诺的用料核销。"""
        with store.edit(self.MODULE):
            entry = store.find(self.MODULE, list_id)
            if entry is None:
                return None, f"{self.ENTITY} {list_id} 不存在或已归档"
            if entry.get("承办人") != undertaker:
                return None, "仅本清单承办人可核销用料"
            if not str(entry.get("用料登记") or "").strip():
                return None, "无已承诺用料，不能核销"
            if entry["status"] not in ("已签收", "施工中"):
                return None, "当前状态不能核销"
            entry["核销人"] = undertaker
            entry["status"] = "已核销"
            entry["pending"] = False
            return entry, f"{undertaker}已完成{entry['清单编号']}用料核销"

    def start(self, list_id: int, undertaker: str):
        """独立开工：须为本清单承办人且授权有效。"""
        with store.edit(self.MODULE):
            entry = store.find(self.MODULE, list_id)
            if entry is None:
                return None, f"{self.ENTITY} {list_id} 不存在或已归档"
            if entry.get("承办人") != undertaker:
                return None, "仅本清单承办人可确认开工"
            if entry.get("授权状态") != "有效":
                return None, "授权已截止，不能开工"
            if entry["status"] != "已签收":
                return None, "清单未签收或已开工"
            entry["status"] = "施工中"
            return entry, f"{undertaker}已确认开工{entry['清单编号']}"

    def review(self, list_id: int, reviewer: str):
        """独立复核：各构件互不影响。"""
        with store.edit(self.MODULE):
            entry = store.find(self.MODULE, list_id)
            if entry is None:
                return None, f"{self.ENTITY} {list_id} 不存在或已归档"
            if entry["status"] != "已核销":
                return None, "清单未核销，不能复核"
            entry["复核人"] = reviewer
            entry["status"] = "已复核"
            return entry, f"{reviewer}已复核{entry['清单编号']}"

    def add_evidence(self, list_id: int, undertaker: str, evidence: str):
        """补录完工证据：跨段清单核销后由承办人补录。"""
        with store.edit(self.MODULE):
            entry = store.find(self.MODULE, list_id)
            if entry is None:
                return None, f"{self.ENTITY} {list_id} 不存在或已归档"
            if entry.get("承办人") != undertaker:
                return None, "仅本清单承办人可补录完工证据"
            if entry["status"] not in ("已签收", "施工中", "已核销"):
                return None, "当前状态不能补录完工证据"
            evidence = str(evidence or "").strip()
            if not evidence:
                return None, "完工证据不能为空"
            existing = str(entry.get("完工证据") or "")
            entry["完工证据"] = f"{existing}；{evidence}" if existing else evidence
            return entry, f"{undertaker}已补录完工证据：{evidence}"
