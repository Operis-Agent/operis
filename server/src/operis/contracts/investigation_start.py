"""조사를 시작할 때 코드가 읽어 에이전트에 넘기는 값. docs/investigation/state.md 1절."""

from datetime import date
from typing import Literal

from operis.contracts.tool_result import KstDatetime, _Contract


class CheckMetric(_Contract):
    """A−B와 95% 신뢰구간. 하루치(day)와 시작일부터 쌓은 값(cumulative)이 있다."""

    metric: Literal["promo", "nonpromo", "total"]
    scope: Literal["day", "cumulative"]
    a_value: float
    b_value: float
    diff: float
    ci_low: float | None
    ci_high: float | None


class CheckSummary(_Contract):
    target_date: date
    status: Literal["no_signal", "watch", "alert"]
    streak_days: int
    excluded_dates: list[date]
    metrics: list[CheckMetric]


class InvestigationStart(_Contract):
    experiment_id: int
    as_of: KstDatetime
    starts_at: KstDatetime
    ends_at: KstDatetime
    check: CheckSummary
    request_text: str | None
    open_questions: list[str]
