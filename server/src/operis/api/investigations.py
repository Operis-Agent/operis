"""알림과 조사. 돌려주는 값은 docs/infra-api/api.md 4절의 '보기만 하는 API'."""

from datetime import UTC, date, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Path
from pydantic import BaseModel
from sqlalchemy.orm import Session

from operis.api.common import ViewSession
from operis.contracts.document_search import PastCase
from operis.contracts.investigation_result import (
    Hypothesis,
    Investigation,
    InvestigationQuery,
    Sentence,
    StopReason,
    SuggestedAction,
)
from operis.contracts.tool_result import KstDatetime, QueryStatus, Verdict
from operis.data_access.operis_db.check_views import (
    CheckView,
    MetricKey,
    alert_checks,
    check_attempts,
    cumulative_metrics,
    investigated_check,
)
from operis.data_access.operis_db.investigations import read_investigation
from operis.rules.investigation_state import Attempt, InvestigationState, pick_attempt

router = APIRouter(prefix="/api")


class MetricView(BaseModel):
    """고객 1인당 결제액(원)의 A−B와 95% 신뢰구간. 판정은 반올림하기 전 값으로 정한다."""

    metric: MetricKey
    a_value: int
    b_value: int
    diff: int
    ci_low: int | None
    ci_high: int | None
    verdict: Verdict | None


class CheckPeriod(BaseModel):
    """점검이 본 기간. as_of는 점검할 때의 집계 시각이다."""

    target_date: date
    period_from: date
    period_to: date
    excluded_dates: list[date]
    as_of: KstDatetime


class QueryStep(BaseModel):
    seq_no: int
    source: str
    selection_reason: str
    status: QueryStatus


class AlertInvestigation(BaseModel):
    """끝나지 않았거나 조사하지 못했으면 결과의 칸은 None이다."""

    state: InvestigationState
    investigation_id: int | None
    job_id: int | None
    steps: list[QueryStep]
    past_cases: list[PastCase]
    sentences: list[Sentence] | None
    suggested_action: SuggestedAction | None


class Alert(CheckPeriod):
    """investigation이 None이면 조사하지 않는 집계 문제이고, 이유는 issue_reason에 있다."""

    check_id: int
    kind: Literal["cannibalization", "data_issue"]
    campaign_code: str
    campaign_name: str
    metrics: list[MetricView]
    issue_reason: str | None
    investigation: AlertInvestigation | None


class Alerts(BaseModel):
    alerts: list[Alert]


class InvestigationView(CheckPeriod):
    """조사 하나. 문장과 후보의 refs는 queries의 seq_no와 row_key를 가리킨다."""

    investigation_id: int
    campaign_code: str
    campaign_name: str
    metrics: list[MetricView]
    state: InvestigationState
    job_id: int | None
    request_text: str | None
    stop_reason: StopReason | None
    sentences: list[Sentence] | None
    suggested_action: SuggestedAction | None
    hypotheses: list[Hypothesis]
    open_questions: list[str]
    queries: list[InvestigationQuery]


@router.get("/alerts")
def list_alerts(session: ViewSession) -> Alerts:
    return Alerts(alerts=[_alert(session, check) for check in alert_checks(session)])


@router.get("/campaigns/{code}/investigations/{investigation_id}")
def show_investigation(
    code: Annotated[str, Path(pattern="^[A-Za-z0-9_-]+$")],
    investigation_id: Annotated[int, Path(ge=0, le=2**63 - 1)],  # DB의 번호가 가질 수 있는 값
    session: ViewSession,
) -> InvestigationView:
    check = investigated_check(session, code, investigation_id)
    if check is None:
        raise HTTPException(404)
    # 상태를 먼저 읽는다. 그사이 조사가 끝나도 '끝남'인데 결과가 빈 답은 나가지 않는다.
    own = [each for each in _attempts(session, check) if each.investigation_id == investigation_id]
    state, _ = pick_attempt(own, datetime.now(UTC))
    saved = read_investigation(session, investigation_id)
    assert saved is not None
    result = saved.result
    if result:
        state = "failed" if result.stop_reason == "failed" else "done"
    return InvestigationView(
        **_period(check),
        investigation_id=investigation_id,
        campaign_code=check.campaign_code,
        campaign_name=check.campaign_name,
        metrics=_metrics(session, check),
        state=state,
        job_id=saved.job_id,
        request_text=saved.question_text,
        stop_reason=result and result.stop_reason,
        sentences=result and result.sentences,
        suggested_action=result and result.suggested_action,
        hypotheses=result.hypotheses if result else [],
        open_questions=result.open_questions if result else [],
        queries=saved.queries,
    )


def _alert(session: Session, check: CheckView) -> Alert:
    is_issue = check.status == "data_issue"
    return Alert(
        **_period(check),
        check_id=check.check_id,
        kind="data_issue" if is_issue else "cannibalization",
        campaign_code=check.campaign_code,
        campaign_name=check.campaign_name,
        metrics=_metrics(session, check),
        issue_reason=check.issue_reason,
        investigation=None if is_issue else _alert_investigation(session, check),
    )


def _alert_investigation(session: Session, check: CheckView) -> AlertInvestigation:
    state, attempt = pick_attempt(_attempts(session, check), datetime.now(UTC))
    saved: Investigation | None = None
    if state == "done" and attempt and attempt.investigation_id is not None:
        saved = read_investigation(session, attempt.investigation_id)
    result = saved and saved.result
    return AlertInvestigation(
        state=state,
        investigation_id=attempt and attempt.investigation_id,
        job_id=attempt and attempt.job_id,
        steps=[
            QueryStep(
                seq_no=each.seq_no,
                source=each.source,
                selection_reason=each.selection_reason,
                status=each.result.status,
            )
            for each in (saved.queries if saved else [])
        ],
        past_cases=[
            PastCase.model_validate(row.values)
            for each in (saved.queries if saved else [])
            if each.source == "past_cases"
            for row in each.result.rows
        ],
        sentences=result and result.sentences,
        suggested_action=result and result.suggested_action,
    )


def _attempts(session: Session, check: CheckView) -> list[Attempt]:
    return [
        Attempt(
            investigation_id=each.investigation_id,
            job_id=each.job_id,
            outcome=None
            if each.stop_reason is None
            else "failed"
            if each.stop_reason == "failed"
            else "done",
            queued_at=each.queued_at,
        )
        for each in check_attempts(session, check)
    ]


def _period(check: CheckView) -> dict[str, Any]:
    return {
        "target_date": check.target_date,
        "period_from": check.starts_on,
        "period_to": check.target_date,
        "excluded_dates": check.excluded_dates,
        "as_of": check.as_of_at,
    }


def _metrics(session: Session, check: CheckView) -> list[MetricView]:
    """집계 문제인 날은 매출을 해석하지 않으므로 판정을 비운다."""
    found = cumulative_metrics(session, check.check_id)
    order: tuple[MetricKey, ...] = ("promo", "nonpromo", "total")
    return [
        MetricView(
            metric=metric,
            a_value=round(value.a_value),
            b_value=round(value.b_value),
            diff=round(value.diff),
            ci_low=None if value.ci_low is None else round(value.ci_low),
            ci_high=None if value.ci_high is None else round(value.ci_high),
            verdict=None if check.status == "data_issue" else value.verdict,
        )
        for metric in order
        if (value := found.get(metric)) is not None
    ]
