"""工点归并申请领域服务：把多条维修工点交给维修方案共同办理的入口。"""
from __future__ import annotations

from app.services.base import BaseModuleService
from app.services.merge_domain import generate_disposal_lists, on_merge_submitted
from app.store import store


class MergeApplyService(BaseModuleService):
    MODULE = "merge_apply"
    ENTITY = "归并申请"
    OPERATION_TERM = "提交归并"
    ACTION_HOLD = None
    LIST_FIELDS = ["申请编号", "对应桥梁", "归并工点", "目标方案", "申请人", "调度员", "申请日期", "备注说明"]
    REQUIRED_FIELDS = ["申请编号", "对应桥梁", "归并工点", "目标方案"]
    STATUS_ORDER = ["待归并", "已归并", "已落待办", "已办结"]
    ACTION_RULES = {"提交归并": "已归并", "落入待办": "已落待办", "办结申请": "已办结"}
    NEGATIVE_ACTIONS = []

    def run_action(self, entry_id: int, action: str):
        if action == "落入待办":
            # 归并结果落到维修待办要同时写申请与处置清单，且必须幂等：
            # 端部办理中断后重试不能增加第二份可执行安排。
            with store.edit_many("merge_apply", "disposal_list"):
                return self._land_to_todo(entry_id)
        return super().run_action(entry_id, action)

    def _land_to_todo(self, entry_id: int):
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if entry["status"] == "已落待办":
            created = generate_disposal_lists(entry)
            if created:
                return entry, f"归并结果已在维修待办，本次补齐{len(created)}份处置清单"
            return entry, "归并结果已在维修待办，重试未新增可执行安排"
        if entry["status"] != "已归并":
            return None, "请先提交归并，再将归并结果落入维修待办"
        created = generate_disposal_lists(entry)
        entry["status"] = "已落待办"
        entry["pending"] = True
        entry["abnormal"] = False
        return entry, f"归并结果已落入维修待办，生成{len(created)}份处置清单"

    def _post_action(self, entry, action):
        if action == "提交归并":
            on_merge_submitted(entry)
