"""매일 점검의 표시와 알림. 규칙은 docs/data-dashboard/daily-check.md 2, 3절."""

from dataclasses import dataclass
from datetime import date
from math import erfc, sqrt
from typing import Literal

from operis.contracts.tool_result import Verdict

CheckStatus = Literal["no_signal", "watch", "alert", "data_issue"]
MissingRecord = Literal["orders", "assignments"]

_MISSING_LABELS: dict[MissingRecord, str] = {"orders": "주문", "assignments": "배정"}


@dataclass(frozen=True)
class CheckRule:
    """승인할 때 정한 기준. experiment_versions의 칸에서 읽는다."""

    allocation_a_bps: int
    ratio_p_threshold: float  # 배정 비율이 우연히 이만큼 벗어날 확률이 이보다 작으면 집계 문제
    alert_streak_days: int


@dataclass(frozen=True)
class DayFacts:
    """점검할 하루의 값. 차이는 A−B이고, 계산할 수 없으면 None이다."""

    day: date
    missing: list[MissingRecord]  # 그날 빠진 기록
    n_a: int
    n_b: int
    promo_diff: float | None  # 그날 하루
    nonpromo_diff: float | None  # 그날 하루
    nonpromo_verdict: Verdict | None  # 시작일부터 쌓인 값
    total_verdict: Verdict | None  # 시작일부터 쌓인 값


@dataclass(frozen=True)
class Streak:
    """바로 앞 점검까지 이어진 신호. 집계 문제인 날은 그 앞의 값을 그대로 가진다."""

    days: int = 0
    started_on: date | None = None
    alerted: bool = False  # 이 신호로 이미 알렸는지


@dataclass(frozen=True)
class CheckResult:
    """daily_checks의 같은 이름 칸에 저장한다."""

    status: CheckStatus
    overall_decline: bool | None
    issue_reason: str | None
    streak_days: int
    signal_started_on: date | None
    alert_sent: bool


def judge_day(facts: DayFacts, before: Streak, rule: CheckRule) -> CheckResult:
    issue = _find_issue(facts, rule)
    if issue is not None:
        return CheckResult("data_issue", None, issue, before.days, before.started_on, False)

    declined = facts.total_verdict == "decreased"
    if not _has_signal(facts):
        return CheckResult("no_signal", declined, None, 0, None, False)

    days = before.days + 1
    started_on = before.started_on or facts.day
    if days < rule.alert_streak_days or facts.nonpromo_verdict != "decreased":
        return CheckResult("watch", declined, None, days, started_on, False)
    return CheckResult("alert", declined, None, days, started_on, not before.alerted)


def needs_investigation(status: str) -> bool:
    return status in ("watch", "alert")


def _has_signal(facts: DayFacts) -> bool:
    if facts.promo_diff is None or facts.nonpromo_diff is None:
        return False
    return facts.promo_diff > 0 > facts.nonpromo_diff


def _find_issue(facts: DayFacts, rule: CheckRule) -> str | None:
    """화면에 보일 이유. 문제가 없으면 None이다."""
    reasons: list[str] = []
    if facts.missing:
        labels = "과 ".join(_MISSING_LABELS[record] for record in facts.missing)
        day = f"{facts.day.month}월 {facts.day.day}일"
        reasons.append(f"{day}의 {labels} 기록이 빠졌습니다.")
    if ratio_p_value(facts.n_a, facts.n_b, rule.allocation_a_bps) < rule.ratio_p_threshold:
        reasons.append(f"배정 비율이 어긋났습니다(A {facts.n_a:,}명, B {facts.n_b:,}명).")
    return " ".join(reasons) or None


def ratio_p_value(n_a: int, n_b: int, allocation_a_bps: int) -> float:
    """정한 비율대로 나눴을 때 우연히 이만큼 벗어날 확률. 50:50이면 설계 2절의 식과 같다."""
    total = n_a + n_b
    if total == 0:
        return 1.0
    share = allocation_a_bps / 10_000
    z = abs(n_a - total * share) / sqrt(total * share * (1 - share))
    return erfc(z / sqrt(2))
