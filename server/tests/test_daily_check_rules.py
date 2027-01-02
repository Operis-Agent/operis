"""점검 표시와 알림의 규칙. 기대값은 docs/data-dashboard/daily-check.md 2, 3절이다."""

from dataclasses import replace
from datetime import date, timedelta

import pytest

from operis.rules.daily_check import CheckResult, CheckRule, DayFacts, Streak, judge_day

RULE = CheckRule(allocation_a_bps=5000, ratio_p_threshold=0.001, alert_streak_days=3)
FIRST_DAY = date(2027, 1, 21)

QUIET = DayFacts(
    day=FIRST_DAY,
    missing=[],
    n_a=1000,
    n_b=1000,
    promo_diff=100.0,
    nonpromo_diff=100.0,
    nonpromo_verdict="no_clear_diff",
    total_verdict="no_clear_diff",
)
SIGNAL = replace(QUIET, nonpromo_diff=-1.0)
CLEAR = replace(SIGNAL, nonpromo_verdict="decreased")
MISSING = replace(QUIET, missing=["orders"], promo_diff=None, nonpromo_diff=None)


def run(*days: DayFacts) -> list[CheckResult]:
    """첫날부터 차례로 점검한다. 저장한 점검에서 다음 날로 넘기는 값도 여기서 만든다."""
    results: list[CheckResult] = []
    for i, facts in enumerate(days):
        last = results[-1] if results else None
        before = Streak()
        if last is not None:
            started = last.signal_started_on
            alerted = any(
                r.alert_sent and r.signal_started_on == started for r in results if started
            )
            before = Streak(last.streak_days, started, alerted)
        results.append(judge_day(replace(facts, day=FIRST_DAY + timedelta(days=i)), before, RULE))
    return results


@pytest.mark.parametrize(
    ("promo", "nonpromo", "status"),
    [
        (1.0, -1.0, "watch"),
        (0.0, -1.0, "no_signal"),
        (1.0, 0.0, "no_signal"),
        (-1.0, -1.0, "no_signal"),
        (1.0, 1.0, "no_signal"),
        (None, None, "no_signal"),
    ],
)
def test_signal_needs_promo_up_and_nonpromo_down(
    promo: float | None, nonpromo: float | None, status: str
) -> None:
    assert run(replace(QUIET, promo_diff=promo, nonpromo_diff=nonpromo))[0].status == status


# 3절의 표 네 줄
@pytest.mark.parametrize(
    ("days", "streaks", "alerts"),
    [
        ([CLEAR, CLEAR, MISSING, CLEAR], [1, 2, 2, 3], [4]),
        ([CLEAR, CLEAR, QUIET, CLEAR], [1, 2, 0, 1], []),
        ([CLEAR, CLEAR, CLEAR, MISSING], [1, 2, 3, 3], [3]),
        ([SIGNAL, SIGNAL, SIGNAL, CLEAR], [1, 2, 3, 4], [4]),
    ],
    ids=["집계 문제를 건너뜀", "신호가 끊김", "알린 뒤 집계 문제", "나중에 뚜렷해짐"],
)
def test_streak_table(days: list[DayFacts], streaks: list[int], alerts: list[int]) -> None:
    results = run(*days)

    assert [r.streak_days for r in results] == streaks
    assert [i for i, r in enumerate(results, 1) if r.alert_sent] == alerts


def test_alert_is_sent_once_per_signal() -> None:
    results = run(*[CLEAR] * 3, CLEAR, SIGNAL, MISSING, CLEAR, QUIET, *[CLEAR] * 3)

    assert [r.status for r in results] == [
        *("watch", "watch", "alert", "alert", "watch", "data_issue", "alert"),
        *("no_signal", "watch", "watch", "alert"),
    ]
    assert [i for i, r in enumerate(results) if r.alert_sent] == [2, 10]
    assert results[6].signal_started_on == FIRST_DAY
    assert results[7].signal_started_on is None
    assert results[10].signal_started_on == FIRST_DAY + timedelta(days=8)


def test_overall_decline_is_shown_beside_any_status_but_data_issue() -> None:
    quiet, watch, issue = (
        run(replace(facts, total_verdict="decreased"))[0] for facts in (QUIET, SIGNAL, MISSING)
    )

    assert (quiet.status, quiet.overall_decline) == ("no_signal", True)
    assert (watch.status, watch.overall_decline) == ("watch", True)
    assert (issue.status, issue.overall_decline) == ("data_issue", None)
    assert run(QUIET)[0].overall_decline is False


# z는 |A−B| ÷ √(A+B)이고 3.29를 넘으면 집계 문제다. 합이 10,000명이면 차이 329명이 경계다.
@pytest.mark.parametrize(
    ("n_a", "n_b", "status"),
    [
        (5164, 4836, "watch"),
        (5165, 4835, "data_issue"),
        (4835, 5165, "data_issue"),
        (0, 0, "watch"),
    ],
)
def test_allocation_ratio(n_a: int, n_b: int, status: str) -> None:
    assert run(replace(SIGNAL, n_a=n_a, n_b=n_b))[0].status == status


def test_allocation_ratio_follows_the_approved_split() -> None:
    rule = replace(RULE, allocation_a_bps=2000)

    assert judge_day(replace(QUIET, n_a=2000, n_b=8000), Streak(), rule).status == "no_signal"
    assert judge_day(replace(QUIET, n_a=5000, n_b=5000), Streak(), rule).status == "data_issue"


def test_issue_reason_names_everything_wrong() -> None:
    both = run(replace(MISSING, missing=["assignments"], n_a=6000, n_b=4000))[0]

    assert run(MISSING)[0].issue_reason == "1월 21일의 주문 기록이 빠졌습니다."
    assert both.issue_reason == (
        "1월 21일의 배정 기록이 빠졌습니다. 배정 비율이 어긋났습니다(A 6,000명, B 4,000명)."
    )
