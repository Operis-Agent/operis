"""조사를 저장하고 읽는다. 저장하는 때와 칸은 docs/investigation/state.md 3절."""

import logging
from collections.abc import Mapping
from datetime import UTC, datetime, time, timedelta
from typing import Any

from pydantic import JsonValue, ValidationError
from sqlalchemy import ARRAY, FetchedValue, column, func, select, table, text, update
from sqlalchemy.orm import Mapped, Session, mapped_column

from operis.contracts.investigation_request import InvestigationRequest
from operis.contracts.investigation_result import (
    Investigation,
    InvestigationQuery,
    InvestigationResult,
    Sentence,
    SentenceKind,
)
from operis.contracts.investigation_start import CheckSummary, InvestigationStart
from operis.contracts.tool_result import KST, ProductConditions, ToolResult
from operis.data_access.operis_db.orm import Base, CleanText, storable

logger = logging.getLogger(__name__)

_checks = table(
    "daily_checks",
    column("check_id"),
    column("experiment_id"),
    column("target_date"),
    column("status"),
    schema="experiment",
)


_READ_START = """
select i.experiment_id, i.check_id, i.question_text, c.target_date, c.status, c.streak_days,
       c.excluded_dates, c.as_of_at, v.starts_at, v.ends_at, p.carryover
from experiment.investigations i
join experiment.daily_checks c using (check_id)
join experiment.approved_versions v on v.experiment_id = i.experiment_id
left join experiment.investigations p on p.investigation_id = i.prev_investigation_id
where i.investigation_id = :investigation_id
"""

_READ_METRICS = """
select metric, scope, a_value, b_value, diff, ci_low, ci_high
from experiment.daily_check_metrics
where check_id = :check_id
order by scope, metric
"""


class InvestigationRow(Base):
    """질문에 답한 기록(chat_answer)도 이 테이블에 있어 kind로 거른다."""

    __tablename__ = "investigations"

    investigation_id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str]
    experiment_id: Mapped[int | None]
    check_id: Mapped[int | None]
    job_id: Mapped[int | None]
    conversation_id: Mapped[int | None]
    question_text: Mapped[str | None]
    asked_by: Mapped[str | None]
    prev_investigation_id: Mapped[int | None]
    # DB의 experiment.clock()이 넣는다.
    started_at: Mapped[datetime] = mapped_column(server_default=FetchedValue())
    finished_at: Mapped[datetime | None]
    stop_reason: Mapped[str | None]
    sentences: Mapped[list[Any] | None]
    observed: Mapped[str | None]
    inferred: Mapped[str | None]
    unverified: Mapped[str | None]
    suggested_action: Mapped[str | None]
    suggested_action_text: Mapped[str | None]
    carryover: Mapped[str | None]
    contains_confidential: Mapped[bool] = mapped_column(server_default=FetchedValue())
    confidential_docs: Mapped[list[str]] = mapped_column(
        ARRAY(CleanText), server_default=FetchedValue()
    )


class QueryRow(Base):
    __tablename__ = "investigation_queries"

    query_id: Mapped[int] = mapped_column(primary_key=True)
    investigation_id: Mapped[int]
    seq_no: Mapped[int]
    source: Mapped[str]
    params: Mapped[dict[str, Any] | None]
    period_from: Mapped[datetime | None]
    period_to: Mapped[datetime | None]
    selection_reason: Mapped[str]
    result: Mapped[dict[str, Any] | None]
    queried_at: Mapped[datetime] = mapped_column(server_default=FetchedValue())
    duration_ms: Mapped[int]


class HypothesisRow(Base):
    __tablename__ = "investigation_hypotheses"

    investigation_id: Mapped[int] = mapped_column(primary_key=True)
    hypothesis_code: Mapped[str] = mapped_column(primary_key=True)
    label: Mapped[str]
    expected: Mapped[str]
    status: Mapped[str]
    unverified_reason: Mapped[str | None]
    evidence: Mapped[dict[str, Any]]
    counter_evidence: Mapped[dict[str, Any]]
    confirmed_issues: Mapped[list[Any]]


def start_investigation(
    session: Session, request: InvestigationRequest, job_id: int | None
) -> int | None:
    """조사 한 줄을 만들고 번호를 준다. 점검이 없거나 집계 문제인 날이면 None이다."""
    with session.begin():
        check_id = session.scalar(
            select(_checks.c.check_id).where(
                _checks.c.experiment_id == request.experiment_id,
                _checks.c.target_date == request.target_date,
                _checks.c.status != "data_issue",
            )
        )
        if check_id is None:
            return None
        # 점검한 날이 더 늦은 조사는 이어받지 않는다.
        previous = (
            select(InvestigationRow.investigation_id)
            .join(_checks, _checks.c.check_id == InvestigationRow.check_id)
            .where(
                InvestigationRow.kind == "investigation",
                InvestigationRow.experiment_id == request.experiment_id,
                InvestigationRow.stop_reason != "failed",
                _checks.c.target_date <= request.target_date,
            )
            .order_by(_checks.c.target_date.desc(), InvestigationRow.investigation_id.desc())
            .limit(1)
        )
        row = InvestigationRow(
            kind="investigation",
            experiment_id=request.experiment_id,
            check_id=check_id,
            job_id=job_id,
            conversation_id=request.conversation_id,
            question_text=request.request_text,
            asked_by=request.requested_by,
            prev_investigation_id=session.scalar(previous),
        )
        session.add(row)
        session.flush()
        return row.investigation_id


def read_start(session: Session, investigation_id: int) -> InvestigationStart:
    """시작한 조사의 점검 결과, 실험 기간, 앞 조사의 남은 의문."""
    with session.begin():
        row = (
            session.execute(text(_READ_START), {"investigation_id": investigation_id})
            .mappings()
            .one()
        )
        metrics = session.execute(text(_READ_METRICS), {"check_id": row["check_id"]}).mappings()
        return InvestigationStart(
            experiment_id=row["experiment_id"],
            as_of=row["as_of_at"],
            starts_at=row["starts_at"],
            ends_at=row["ends_at"],
            check=CheckSummary.model_validate(
                dict(row) | {"metrics": [dict(each) for each in metrics]}
            ),
            request_text=row["question_text"],
            open_questions=str(row["carryover"] or "").splitlines(),
        )


def save_query(
    session: Session,
    investigation_id: int,
    *,
    source: str,
    params: Mapping[str, JsonValue],
    selection_reason: str,
    result: ToolResult,
    duration_ms: int,
) -> None:
    """조회할 때마다 바로 저장한다. 조사가 끊겨도 기록이 남는다."""
    asked = dict(params)
    if result.status not in ("ok", "missing"):
        # 틀린 값과 모르는 칸 이름에는 고객 번호가 있을 수 있다. 도구가 거른 것만 남긴다(P-72).
        asked = {name: value for name, value in result.conditions.items() if name in params}
    period_from, period_to = _period(asked)
    with session.begin():
        session.add(
            QueryRow(
                investigation_id=investigation_id,
                seq_no=result.query_no,
                source=source,
                params=asked,
                period_from=period_from,
                period_to=period_to,
                # DB는 빈 이유를 받지 않는다. 이유 때문에 조회 기록을 잃지 않게 한다.
                selection_reason=storable(selection_reason).strip() or "(이유를 적지 않음)",
                result=result.model_dump(mode="json"),
                duration_ms=duration_ms,
            )
        )


def _period(params: Mapping[str, JsonValue]) -> tuple[datetime | None, datetime | None]:
    """시작일 0시와 끝일 다음 날 0시. 기간이 없거나 잘못 넣은 조회면 둘 다 None이다."""
    try:
        asked = ProductConditions.model_validate(params)
        # DB는 UTC로 돌려주므로, UTC로 바꿀 수 없는 먼 날짜는 저장해도 읽지 못한다.
        return (
            datetime.combine(asked.period_from, time(), KST).astimezone(UTC),
            datetime.combine(asked.period_to + timedelta(days=1), time(), KST).astimezone(UTC),
        )
    except (ValidationError, OverflowError):
        return None, None


def finish_investigation(
    session: Session, investigation_id: int, result: InvestigationResult
) -> bool:
    """결론과 원인 후보를 함께 저장한다. 이미 닫힌 조사면 저장하지 않고 False를 준다."""
    sentences = result.sentences
    with session.begin():
        # 끊긴 것으로 보고 닫은 조사에 뒤늦게 덮어쓰지 않는다.
        closed = session.scalar(
            update(InvestigationRow)
            .where(
                InvestigationRow.investigation_id == investigation_id,
                InvestigationRow.kind == "investigation",
                InvestigationRow.finished_at.is_(None),
            )
            .values(
                # 끊긴 조사를 다른 기준 시각에서 닫아도 시작보다 이르지 않게 한다.
                finished_at=func.greatest(InvestigationRow.started_at, func.experiment.clock()),
                stop_reason=result.stop_reason,
                sentences=None if sentences is None else [each.model_dump() for each in sentences],
                observed=_text(sentences, "observed"),
                inferred=_text(sentences, "inferred"),
                unverified=_text(sentences, "unverified"),
                suggested_action=result.suggested_action,
                suggested_action_text=_text(sentences, "suggested_action"),
                carryover="\n".join(result.open_questions) or None,
                contains_confidential=bool(result.confidential_docs),
                confidential_docs=result.confidential_docs,
            )
            .returning(InvestigationRow.investigation_id)
        )
        if closed is None:
            logger.warning("이미 닫힌 조사라 결과를 저장하지 않음: %s", investigation_id)
            return False
        session.add_all(
            HypothesisRow(investigation_id=investigation_id, **each.model_dump())
            for each in result.hypotheses
        )
    return True


def _text(sentences: list[Sentence] | None, kind: SentenceKind) -> str | None:
    """종류가 같은 문장을 이은 글. 그런 문장이 없으면 None이다."""
    return " ".join(each.text for each in sentences or [] if each.kind == kind) or None


def read_investigation(session: Session, investigation_id: int) -> Investigation | None:
    with session.begin():
        row = session.scalar(
            select(InvestigationRow).where(
                InvestigationRow.investigation_id == investigation_id,
                InvestigationRow.kind == "investigation",
            )
        )
        if row is None:
            return None
        queries = session.scalars(
            select(QueryRow)
            .where(QueryRow.investigation_id == investigation_id)
            .order_by(QueryRow.seq_no)
        )
        hypotheses = session.scalars(
            select(HypothesisRow)
            .where(HypothesisRow.investigation_id == investigation_id)
            .order_by(HypothesisRow.hypothesis_code)
        )
        values = _values(row)
        if row.finished_at is not None:
            values["result"] = values | {
                "hypotheses": [_values(each) for each in hypotheses],
                "open_questions": (row.carryover or "").splitlines(),
            }
        else:
            values["result"] = None
        values["queries"] = [InvestigationQuery.model_validate(_values(each)) for each in queries]
        return Investigation.model_validate(values)


def _values(row: Base) -> dict[str, Any]:
    return {name: getattr(row, name) for name in type(row).__mapper__.columns.keys()}
