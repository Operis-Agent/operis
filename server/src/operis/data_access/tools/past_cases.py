"""과거 사례. 최종 결정까지 저장한 기록만 찾는다. 카드는 docs/chat/document-search.md 6절이다."""

import re
from datetime import date, datetime

import psycopg

from operis.contracts.document_search import (
    ChangedCondition,
    ConditionField,
    MetricName,
    PastCase,
    PastCaseConditions,
    PastMetric,
    SharedCondition,
)
from operis.contracts.tool_result import ResultRow, ToolResult
from operis.data_access.posong.connection import Scenario
from operis.data_access.posong.past_records import (
    CurrentEvent,
    PastRecord,
    current_event,
    past_records,
)
from operis.data_access.tools._run import run_query

_UNIT = "고객 1인당 결제액(원)"
_METRICS: dict[MetricName, str] = {"promo": "promo", "non_promo": "nonpromo", "all": "total"}
_SEASONS = ("겨울", "봄", "여름", "가을")


def past_cases(
    scenario: Scenario, as_of: datetime | None, experiment_id: int, query_no: int
) -> ToolResult:
    """AI가 넣는 조건은 없다. 실패해도 예외를 내지 않는다."""
    conditions = PastCaseConditions(experiment_id=experiment_id).model_dump(mode="json")

    def read(conn: psycopg.Connection, _: None) -> ToolResult:
        event = current_event(conn, experiment_id)
        if event is None:
            raise ValueError("설정안이 없는 실험입니다.")
        cases = [to_case(record, event) for record in past_records(conn)]
        cases.sort(key=lambda case: not case.is_similar)
        return ToolResult(
            query_no=query_no,
            status="ok",
            rows=[
                ResultRow(
                    row_key=case.record_code,
                    status="ok",
                    values=case.model_dump(mode="json"),
                    unit=None,
                    diff=None,
                    verdict=None,
                )
                for case in cases
            ],
            product_names=None,
            shared_by_both=None,
            conditions=conditions,
            as_of=as_of,
            sources=["experiment.promotion_records"],
            gaps=None,
            next_action=None if cases else "과거 사례가 없다고 답한다.",
        )

    return run_query(
        lambda: None,
        read,
        scenario=scenario,
        as_of=as_of,
        query_no=query_no,
        failed_conditions=conditions,
    )


def to_case(record: PastRecord, event: CurrentEvent) -> PastCase:
    similarities, differences = _compare_conditions(record, event)
    return PastCase(
        record_code=record.record_code,
        event_name=record.event_name or None,
        period_from=record.period_start,
        period_to=record.period_end,
        decision=record.decision,
        decision_reason=record.decision_reason or None,
        metrics=_to_metrics(record, event),
        similarities=similarities,
        differences=differences,
        is_similar=any(shared.field == "product_category" for shared in similarities),
        security_level=record.security_level,
    )


def _compare_conditions(
    record: PastRecord, event: CurrentEvent
) -> tuple[list[SharedCondition], list[ChangedCondition]]:
    """네 조건을 견준다. 어느 한쪽에 값이 없는 조건은 같다고도 다르다고도 하지 않는다."""
    words = _common_words(event.categories)
    past_words = _words(record.product_group or "")
    both = "·".join(word for word in words if word in past_words)
    pairs: dict[ConditionField, tuple[str | None, str | None]] = {
        "slot_location": (record.slot_location, event.slot_location),
        "product_category": (both or record.product_group, both or "·".join(words)),
        "discount_rate": (_percent(record.discount_bps), _percent(event.discount_bps)),
        "season": (_season(record.period_start), _season(event.period_start)),
    }
    similarities: list[SharedCondition] = []
    differences: list[ChangedCondition] = []
    for field, (past, current) in pairs.items():
        if not past or not current:
            continue
        if past == current:
            similarities.append(SharedCondition(field=field, value=current))
        else:
            differences.append(ChangedCondition(field=field, past=past, current=current))
    return similarities, differences


def _words(category: str) -> list[str]:
    """분류 이름을 가운뎃점과 괄호로 나눈 낱말. "신발(스니커즈)"는 신발과 스니커즈다."""
    return [word.strip() for word in re.split(r"[·()]", category) if word.strip()]


def _common_words(categories: list[str]) -> list[str]:
    """모든 분류에 든 낱말. 없으면 나온 낱말 모두다."""
    split = [_words(category) for category in categories]
    every = list(dict.fromkeys(word for words in split for word in words))
    return [word for word in every if all(word in words for words in split)] or every


def _percent(bps: int | None) -> str | None:
    return None if bps is None else f"{bps / 100:g}%"


def _season(start: date) -> str:
    """시작한 달로 정한다. 12~2월이 겨울이다."""
    return _SEASONS[start.month % 12 // 3]


def _to_metrics(record: PastRecord, event: CurrentEvent) -> list[PastMetric]:
    reason = _why_not_comparable(record, event)
    metrics: list[PastMetric] = []
    for name, key in _METRICS.items():
        saved = record.metrics.get(key) or {}
        if saved.get("diff") is not None:
            ci_low, ci_high = saved.get("ci") or (None, None)
            metrics.append(
                PastMetric(
                    name=name,
                    value=saved["diff"],
                    ci_low=ci_low,
                    ci_high=ci_high,
                    comparable=reason is None,
                    reason=reason,
                )
            )
    return metrics


def _why_not_comparable(record: PastRecord, event: CurrentEvent) -> str | None:
    """뜻이나 기간이 다른 숫자는 견주지 않는다(P-56)."""
    unit = record.metrics.get("unit")
    if not unit:
        return "기록에 단위가 없어 같은 지표인지 알 수 없다."
    if unit != _UNIT:
        return "그때와 이번의 지표가 뜻이 다르다."
    if not event.has_started:
        return "이번 행사가 아직 시작하지 않아 견줄 결과가 없다."
    if not event.is_over:
        return "이번 행사가 진행 중이라 기간이 다르다."
    past = (record.period_end - record.period_start).days + 1
    current = (event.period_end - event.period_start).days + 1
    if past != current:
        return f"그때는 {past}일, 이번은 {current}일이라 기간이 다르다."
    return None
