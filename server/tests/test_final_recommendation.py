"""종료 후 권장의 규칙. 기대값은 docs/data-dashboard/final-recommendation.md 1, 4절이다."""

from dataclasses import replace
from datetime import date, datetime, timedelta, timezone

import pytest

from operis.contracts.tool_result import Verdict
from operis.data_access.posong.connection import Scenario, read_posong
from operis.data_access.posong.sales_metrics import sales_metrics
from operis.rules.final_recommendation import (
    EndFacts,
    EndRule,
    HoldReason,
    Recommendation,
    recommend,
)

RULE = EndRule(
    allocation_a_bps=5000,
    ratio_p_threshold=0.001,
    required_n_per_group=21_971,
    min_lift_amount=4000,
)
CLEAR_GAIN = EndFacts(
    n_a=25_000,
    n_b=25_000,
    condition_changed=False,
    total_diff=5231.0,
    total_verdict="increased",
)
SHORT = replace(CLEAR_GAIN, n_a=22_000, n_b=21_970)

EXPAND = Recommendation("expand")


def hold(*reasons: HoldReason) -> Recommendation:
    return Recommendation("hold", reasons)


@pytest.mark.parametrize(
    ("facts", "expected"),
    [
        (CLEAR_GAIN, EXPAND),
        (
            replace(CLEAR_GAIN, total_diff=-3000.0, total_verdict="decreased"),
            Recommendation("keep"),
        ),
        (replace(CLEAR_GAIN, total_diff=-150.0, total_verdict="no_clear_diff"), hold("unclear")),
        # 최소 증가액을 넘어도 뚜렷하지 않으면 확대하지 않는다.
        (replace(CLEAR_GAIN, total_verdict="no_clear_diff"), hold("unclear")),
        (replace(CLEAR_GAIN, total_diff=None, total_verdict=None), hold("unclear")),
        (replace(CLEAR_GAIN, total_diff=3999.0), hold("below_min_lift")),
        (replace(CLEAR_GAIN, total_diff=4000.0), hold("below_min_lift")),
        (replace(CLEAR_GAIN, total_diff=4000.01), EXPAND),
    ],
)
def test_choice_follows_total_result(facts: EndFacts, expected: Recommendation) -> None:
    assert recommend(facts, RULE) == expected


@pytest.mark.parametrize("verdict", ["increased", "decreased", "no_clear_diff"])
def test_too_few_customers_holds_whatever_the_result(verdict: Verdict) -> None:
    for facts in (SHORT, replace(CLEAR_GAIN, n_a=21_970, n_b=22_000)):
        result = recommend(replace(facts, total_verdict=verdict), RULE)
        assert result == hold("not_enough_customers")


def test_exactly_enough_customers_is_enough() -> None:
    assert recommend(replace(CLEAR_GAIN, n_a=21_971, n_b=21_971), RULE) == EXPAND


def test_unknown_required_number_holds() -> None:
    rule = replace(RULE, required_n_per_group=None)
    assert recommend(CLEAR_GAIN, rule) == hold("not_enough_customers")


def test_changed_condition_holds() -> None:
    assert recommend(replace(CLEAR_GAIN, condition_changed=True), RULE) == hold("condition_changed")


def test_uneven_groups_hold_but_the_approved_split_does_not() -> None:
    uneven = replace(CLEAR_GAIN, n_a=40_000)

    assert recommend(uneven, RULE) == hold("allocation_ratio")
    split = replace(RULE, allocation_a_bps=8000)
    assert recommend(replace(uneven, n_a=100_000), split) == EXPAND


def test_every_reason_is_listed_in_order() -> None:
    facts = replace(CLEAR_GAIN, n_a=25_000, n_b=10_000, condition_changed=True)

    assert recommend(replace(SHORT, condition_changed=True, n_a=21_970), RULE) == hold(
        "condition_changed", "not_enough_customers"
    )
    assert recommend(facts, RULE) == hold(
        "allocation_ratio", "condition_changed", "not_enough_customers"
    )


@pytest.mark.usefixtures("db_url")
@pytest.mark.parametrize(
    ("scenario", "expected"), [("offset", hold("unclear")), ("growth", EXPAND)]
)
def test_demo_data(scenario: Scenario, expected: Recommendation) -> None:
    after_end = datetime(2027, 2, 4, 9, tzinfo=timezone(timedelta(hours=9)))
    with read_posong(scenario, after_end) as conn:
        metrics = sales_metrics(conn, 1, date(2027, 2, 3))
    total = metrics.comparisons["total", "cumulative"]
    facts = EndFacts(metrics.n_a, metrics.n_b, False, total.diff, total.verdict)

    assert recommend(facts, RULE) == expected
