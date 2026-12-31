from decimal import Decimal

import pytest

from operis.data_access.metrics import Comparison, GroupSums, compare


def group(*amounts: int) -> GroupSums:
    """고객별 결제액으로 합계를 만든다."""
    return GroupSums(n=len(amounts), s1=sum(amounts), s2=sum(x * x for x in amounts))


def test_matches_hand_calculation() -> None:
    # 평균 10,000과 1,000. 흩어짐 1억과 300만. √(1억/3 + 300만/3) = 5859.465...
    result = compare(group(0, 10_000, 20_000), group(0, 0, 3_000))

    assert result is not None
    assert (result.a_value, result.b_value, result.diff) == (10_000, 1_000, 9_000)
    assert result.ci_low == pytest.approx(-2484.317564)
    assert result.ci_high == pytest.approx(20484.317564)
    assert result.p_value == pytest.approx(0.124544184)
    assert result.verdict == "no_clear_diff"


def test_verdict_follows_the_interval() -> None:
    high, low = group(9_000, 10_000, 11_000), group(0, 1_000, 2_000)

    up, down = compare(high, low), compare(low, high)

    assert up is not None and up.verdict == "increased"
    assert up.ci_low is not None and up.ci_low > 0
    assert up.p_value is not None and up.p_value < 0.05
    assert down is not None and down.verdict == "decreased"
    assert down.ci_high is not None and down.ci_high < 0
    assert down.p_value == up.p_value


@pytest.mark.parametrize(("a", "b"), [(group(), group(1, 2)), (group(1, 2), group())])
def test_no_customers_cannot_be_compared(a: GroupSums, b: GroupSums) -> None:
    assert compare(a, b) is None


@pytest.mark.parametrize(
    ("a", "b", "values"),
    [
        (group(500), group(0, 100), (500, 50, 450)),
        (group(0, 100), group(500), (50, 500, -450)),
        (group(0, 0), group(0, 0, 0), (0, 0, 0)),
    ],
    ids=["A 1명", "B 1명", "모두 0원"],
)
def test_values_without_interval(
    a: GroupSums, b: GroupSums, values: tuple[float, float, float]
) -> None:
    # 나머지 칸은 None이다.
    assert compare(a, b) == Comparison(*values)


def test_one_group_all_zero_still_has_interval() -> None:
    result = compare(group(0, 0, 0), group(0, 1_000, 2_000))

    assert result is not None
    assert result.diff == -1_000
    assert result.ci_low is not None and result.p_value is not None


def test_large_db_sums_keep_zero_spread() -> None:
    # DB는 합계를 Decimal로 준다. 18,719명이 모두 같은 금액이면 흩어짐은 정확히 0이다.
    n, amount = 18_719, Decimal("1234567.89")
    same = GroupSums(n=n, s1=n * amount, s2=n * amount**2)

    assert compare(same, same) == Comparison(1234567.89, 1234567.89, 0)


def test_equal_averages_give_exactly_zero() -> None:
    # 점검은 차이가 정확히 0이면 '관찰 필요'로 보지 않는다(daily-check.md 2절).
    result = compare(group(0, 0, 1), group(0, 0, 0, 0, 1, 1))

    assert result is not None
    assert result.diff == 0
    assert result.p_value == 1
    assert result.verdict == "no_clear_diff"
