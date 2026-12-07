"""储量补评流程路由：评估查询、待补评受理单全流程与原方案续办。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field

from app.schemas import ActionResult
from app.services import service_for

router = APIRouter(prefix="/api", tags=["储量补评"])


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class SupplementPayload(_Strict):
    zone_no: str = Field(alias="矿区编号", min_length=1)
    mineral: str = Field(alias="矿种", min_length=1)
    source_application: str = Field(alias="原申请号", min_length=1)
    reason: str = Field(default="", alias="缺评原因")
    provided_evidence: list[str] = Field(default_factory=list, alias="已交证据")


class ClaimPayload(_Strict):
    assessor: str = Field(alias="评估人", min_length=1)


class SamplingPayload(_Strict):
    sampling_fact: str = Field(alias="采样事实", min_length=1)


class FormalReportPayload(_Strict):
    report_no: str = Field(alias="报告编号", min_length=1)
    agency: str = Field(alias="评估机构", min_length=1)
    validity: str = Field(alias="有效期", min_length=1)
    evidence: list[str] = Field(default_factory=list, alias="完整材料")


class ConclusionPayload(_Strict):
    conclusion: str = Field(alias="补评结论", min_length=1)


class EvidencePayload(_Strict):
    evidence: list[str] = Field(alias="补交证据", min_length=1)


class FailurePayload(_Strict):
    reason: str = Field(default="补评未通过", alias="失败原因")


def _result(entry: dict[str, Any] | None, message: str) -> ActionResult:
    return ActionResult(ok=entry is not None, message=message, entry=entry)


# ---------------------------------------------------------------- 评估查询
@router.get("/reserve/evaluation/{zone_no}")
def reserve_evaluation(
    zone_no: str, mineral: str = Query(default="", description="矿种，用于核对所缺证据"),
) -> dict[str, Any]:
    """评估查询接口：返回没有评估或现有材料无效的原因、依据与待办。"""
    return service_for("reserve").evaluate_zone(zone_no, mineral)


# ---------------------------------------------------------------- 受理建档
@router.post("/reserve_review", response_model=ActionResult, status_code=201)
def create_supplement(payload: SupplementPayload) -> ActionResult:
    review = service_for("reserve_review")
    entry, errors = review.create_supplement(
        zone_no=payload.zone_no,
        mineral=payload.mineral,
        source_application=payload.source_application,
        reason=payload.reason,
        provided_evidence=payload.provided_evidence,
    )
    if entry is None:
        return ActionResult(ok=False, message="；".join(errors))
    return ActionResult(ok=True, message=f"待补评受理单已登记：{entry['受理单号']}", entry=entry)


@router.get("/reserve_review/{review_id}/guidance")
def review_guidance(review_id: int) -> dict[str, Any]:
    """评估人指引：本次补评能否出具用于原方案的结论，或已被正式报告满足。"""
    return service_for("reserve_review").guidance(review_id)


@router.post("/reserve_review/{review_id}/claim", response_model=ActionResult)
def claim_review(review_id: int, payload: ClaimPayload) -> ActionResult:
    entry, message = service_for("reserve_review").claim(review_id, payload.assessor)
    return _result(entry, message)


@router.post("/reserve_review/{review_id}/sampling", response_model=ActionResult)
def submit_sampling(review_id: int, payload: SamplingPayload) -> ActionResult:
    entry, message = service_for("reserve_review").submit_sampling(
        review_id, payload.sampling_fact)
    return _result(entry, message)


@router.post("/reserve_review/{review_id}/formal-report", response_model=ActionResult)
def register_formal_report(review_id: int, payload: FormalReportPayload) -> ActionResult:
    entry, message = service_for("reserve_review").register_formal_report(
        review_id, payload.report_no, payload.agency, payload.validity, payload.evidence)
    return _result(entry, message)


@router.post("/reserve_review/{review_id}/evidence", response_model=ActionResult)
def submit_evidence(review_id: int, payload: EvidencePayload) -> ActionResult:
    entry, message = service_for("reserve_review").submit_evidence(
        review_id, payload.evidence)
    return _result(entry, message)


@router.post("/reserve_review/{review_id}/conclusion", response_model=ActionResult)
def issue_conclusion(review_id: int, payload: ConclusionPayload) -> ActionResult:
    entry, message = service_for("reserve_review").issue_conclusion(
        review_id, payload.conclusion)
    return _result(entry, message)


@router.post("/reserve_review/{review_id}/fail", response_model=ActionResult)
def mark_failed(review_id: int, payload: FailurePayload) -> ActionResult:
    entry, message = service_for("reserve_review").mark_failed(review_id, payload.reason)
    return _result(entry, message)


@router.post("/reserve_review/{review_id}/redispatch", response_model=ActionResult)
def redispatch(review_id: int) -> ActionResult:
    entry, message = service_for("reserve_review").redispatch(review_id)
    return _result(entry, message)


@router.post("/reserve_review/{review_id}/withdraw", response_model=ActionResult)
def withdraw(review_id: int) -> ActionResult:
    entry, message = service_for("reserve_review").withdraw(review_id)
    return _result(entry, message)


# ---------------------------------------------------------------- 原方案续办
@router.post("/plan/{plan_id}/continue")
def continue_plan(plan_id: int) -> dict[str, Any]:
    """经办人只按原申请号提交继续核验，不指定取谁的报告或是否撤回补评。"""
    return service_for("plan").continue_application(plan_id)
