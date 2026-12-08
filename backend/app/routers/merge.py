"""工点归并专属接口：归并追溯、清单签收/用料/核销/复核、维修端提交核对。

通用资源路由只承载无参数动作；签收范围、承办人、用料等带参数的流转
由本路由进入，业务判断全部落在 app/services。
"""
from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel

from app.schemas import ActionResult
from app.services import service_for
from app.services.disposal_list import DisposalListService
from app.services.merge_domain import submit_execution, trace_apply

router = APIRouter(prefix="/api/merge", tags=["工点归并"])


def _disposal_service() -> DisposalListService:
    service = service_for("disposal_list")
    assert isinstance(service, DisposalListService)
    return service


class ClaimPayload(BaseModel):
    承办人: str
    对应桥梁: str


class DispatchPayload(BaseModel):
    获准承办: str


class RequisitionPayload(BaseModel):
    承办人: str
    用料: str


class PartyPayload(BaseModel):
    承办人: str


class ReviewPayload(BaseModel):
    复核人: str


class EvidencePayload(BaseModel):
    承办人: str
    完工证据: str


@router.get("/apply/{apply_id}/trace")
def merge_trace(apply_id: int):
    """归并办理追溯：用料由谁办完、乙可否直接从新单确认施工、桥缺件。"""
    result, message = trace_apply(apply_id)
    return ActionResult(ok=result is not None, message=message, entry=result)


@router.post("/disposal_list/{list_id}/dispatch", response_model=ActionResult)
def dispatch_list(list_id: int, payload: DispatchPayload) -> ActionResult:
    """调度员确认获准接管的承办人。"""
    entry, message = _disposal_service().dispatch(list_id, payload.获准承办.strip())
    return ActionResult(ok=entry is not None, message=message, entry=entry)


@router.post("/disposal_list/{list_id}/claim", response_model=ActionResult)
def claim_list(list_id: int, payload: ClaimPayload) -> ActionResult:
    """承办人签领本桥实际选中的范围；重叠段不能同时发给双方。"""
    entry, message = _disposal_service().claim(
        list_id, payload.承办人.strip(), payload.对应桥梁.strip())
    return ActionResult(ok=entry is not None, message=message, entry=entry)


@router.post("/disposal_list/{list_id}/requisition", response_model=ActionResult)
def requisition_list(list_id: int, payload: RequisitionPayload) -> ActionResult:
    """材料领用：用料事实只追加、不改写。"""
    entry, message = _disposal_service().requisition(
        list_id, payload.承办人.strip(), payload.用料.strip())
    return ActionResult(ok=entry is not None, message=message, entry=entry)


@router.post("/disposal_list/{list_id}/expire", response_model=ActionResult)
def expire_list(list_id: int, payload: PartyPayload) -> ActionResult:
    """授权截止。"""
    entry, message = _disposal_service().expire(list_id, payload.承办人.strip())
    return ActionResult(ok=entry is not None, message=message, entry=entry)


@router.post("/disposal_list/{list_id}/writeoff", response_model=ActionResult)
def writeoff_list(list_id: int, payload: PartyPayload) -> ActionResult:
    """用料核销：授权已截止仍允许完成已承诺的用料核销。"""
    entry, message = _disposal_service().writeoff(list_id, payload.承办人.strip())
    return ActionResult(ok=entry is not None, message=message, entry=entry)


@router.post("/disposal_list/{list_id}/start", response_model=ActionResult)
def start_list(list_id: int, payload: PartyPayload) -> ActionResult:
    """独立开工。"""
    entry, message = _disposal_service().start(list_id, payload.承办人.strip())
    return ActionResult(ok=entry is not None, message=message, entry=entry)


@router.post("/disposal_list/{list_id}/review", response_model=ActionResult)
def review_list(list_id: int, payload: ReviewPayload) -> ActionResult:
    """独立复核。"""
    entry, message = _disposal_service().review(list_id, payload.复核人.strip())
    return ActionResult(ok=entry is not None, message=message, entry=entry)


@router.post("/disposal_list/{list_id}/evidence", response_model=ActionResult)
def evidence_list(list_id: int, payload: EvidencePayload) -> ActionResult:
    """补录跨段完工证据。"""
    entry, message = _disposal_service().add_evidence(
        list_id, payload.承办人.strip(), payload.完工证据.strip())
    return ActionResult(ok=entry is not None, message=message, entry=entry)


@router.post("/repair_plan/{plan_id}/submit_execution")
def repair_submit_execution(plan_id: int):
    """维修端提交有权执行的一组工点，核对谁还要补录跨段的完工证据。"""
    result, message = submit_execution(plan_id)
    return ActionResult(ok=result is not None, message=message, entry=result)
