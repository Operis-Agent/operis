from datetime import date, datetime
from typing import Any
from unittest.mock import MagicMock

import psycopg
import pytest
from conftest import split_coverage_by_arm
from test_tool_result import check_compared_products, check_tool_result

from operis.contracts.tool_result import KST, Gap, ProductConditions, ToolResult
from operis.contracts.tool_result_fakes import PRODUCT_SALES_COMPARISON, PRODUCT_SALES_NON_PROMO
from operis.data_access.metrics import Comparison
from operis.data_access.posong.compared_rows import ComparedRow
from operis.data_access.posong.connection import Scenario, read_posong, set_as_of
from operis.data_access.posong.experiment_days import ExperimentDay
from operis.data_access.posong.products import Product, experiment_products
from operis.data_access.posong.sales_metrics import (
    compare_sales,
    count_buyers,
    sales_days,
    sales_metrics,
)
from operis.data_access.tools import _run
from operis.data_access.tools import product_sales as sales_tool
from operis.data_access.tools._compare import pick_rows
from operis.data_access.tools.product_sales import product_sales

AS_OF = datetime(2027, 1, 28, 7, tzinfo=KST)
WEEK: dict[str, Any] = {"period_from": "2027-01-21", "period_to": "2027-01-27"}
KNITS = [row.row_key for row in PRODUCT_SALES_COMPARISON.rows[1:]]


def ask(
    params: dict[str, Any], scenario: Scenario = "offset", as_of: datetime = AS_OF
) -> ToolResult:
    result = product_sales(scenario, as_of, 1, 1, params)
    check_tool_result(result)
    return result


@pytest.mark.usefixtures("reader")
@pytest.mark.parametrize("fake", [PRODUCT_SALES_NON_PROMO, PRODUCT_SALES_COMPARISON])
def test_real_result_equals_fake(fake: ToolResult) -> None:
    params = WEEK | {"product_group": fake.conditions["product_group"]}

    assert product_sales("offset", AS_OF, 1, fake.query_no, params) == fake


@pytest.mark.usefixtures("reader")
def test_splits_the_decrease_as_documented() -> None:
    # tools.md 3-1. 비교 니트 8개와 나머지 비행사 상품, 기준 시각 9시.
    result = ask(WEEK | {"product_codes": KNITS}, as_of=AS_OF.replace(hour=9))

    check_compared_products(result)
    diffs = {row.row_key: row.diff for row in result.rows}
    for key, won in {"total": (-1371, -1701, -1041), "other_non_promo": (-939, -1859, -19)}.items():
        diff = diffs[key]
        assert diff is not None and diff.ci_low is not None and diff.ci_high is not None
        assert (round(diff.value), round(diff.ci_low), round(diff.ci_high)) == won
    assert result.rows[-1].row_key == "other_non_promo"
    assert result.next_action is None


@pytest.mark.usefixtures("reader")
def test_others_row_needs_only_non_promo_products() -> None:
    codes = ["PRD-00102", *KNITS]  # 앞의 것은 행사 상품이다.

    assert "other_non_promo" not in {r.row_key for r in ask(WEEK | {"product_codes": codes}).rows}


def test_all_products_add_up_to_the_dashboard(changed: psycopg.Connection) -> None:
    result = ask(WEEK)
    dashboard = sales_metrics(changed, 1, date(2027, 1, 27)).comparisons["total", "cumulative"]

    total = result.rows[0].diff
    assert total is not None and total.ci_low is not None and dashboard.ci_low is not None
    assert (total.value, total.ci_low) == (round(dashboard.diff, 2), round(dashboard.ci_low, 2))
    assert result.conditions["product_count"] == 179


@pytest.mark.usefixtures("reader")
def test_missing_day_is_not_zero() -> None:
    whole_day = Gap(
        from_=datetime(2027, 1, 26, tzinfo=KST), to=datetime(2027, 1, 27, tzinfo=KST), arm="both"
    )
    only_missing = WEEK | {"period_from": "2027-01-26", "period_to": "2027-01-26"}

    week = ask(WEEK | {"product_group": "promo"}, "gap")
    day = ask(only_missing | {"product_codes": KNITS[:1]}, "gap")

    assert (week.status, week.gaps) == ("ok", [whole_day])
    check_compared_products(week)
    assert (day.status, day.rows, day.gaps) == ("missing", [], [whole_day])
    assert set(day.product_names or {}) == {KNITS[0]}


def test_missing_assignment_hours_are_reported(changed: psycopg.Connection) -> None:
    gap = Gap(
        from_=datetime(2027, 1, 26, 13, tzinfo=KST),
        to=datetime(2027, 1, 26, 15, tzinfo=KST),
        arm="both",
    )
    before = ask(WEEK).rows[0]
    changed.execute(
        "update experiment.collection_day_coverage"
        " set status = 'partial', gap_from = %s, gap_to = %s"
        " where stream = 'assignment' and coverage_date = '2027-01-26'",
        [gap.from_, gap.to],
    )

    after = ask(WEEK)

    assert after.gaps == [gap]
    # 두 시간만 빠졌어도 그날의 결제액은 두 그룹에서 모두 뺀다.
    assert after.rows[0].values is not None and before.values is not None
    assert all(after.rows[0].values[k] < before.values[k] for k in before.values)  # type: ignore[operator]


@pytest.mark.parametrize("arm", ["A", "B"])
def test_gap_of_one_group_removes_the_day_from_both(changed: psycopg.Connection, arm: str) -> None:
    split_coverage_by_arm(changed)
    missing = (
        "update experiment.collection_day_coverage set status = 'missing'"
        " where stream = 'assignment' and coverage_date = '2027-01-26' and arm_code = any(%s)"
    )
    changed.execute(missing, [[arm]])
    one_side = ask(WEEK)

    changed.execute(missing, [["A", "B"]])
    both = ask(WEEK)

    assert [(g.from_.day, g.arm) for g in one_side.gaps or []] == [(26, arm)]
    assert [(g.from_.day, g.arm) for g in both.gaps or []] == [(26, "both")]
    assert one_side.rows == both.rows


def test_one_row_for_each_group_changes_nothing(changed: psycopg.Connection) -> None:
    before = ask(WEEK), sales_days(changed, 1)

    split_coverage_by_arm(changed)

    assert (ask(WEEK), sales_days(changed, 1)) == before


@pytest.mark.usefixtures("reader")
def test_hidden_products_come_after_the_order() -> None:
    first_day = {"period_from": "2027-01-21", "period_to": "2027-01-21"}

    result = ask(first_day | {"product_group": "comparison"})

    check_compared_products(result)
    assert "low_count" in {row.status for row in result.rows}
    assert "비웠습니다" in (result.next_action or "")


@pytest.mark.usefixtures("reader")
@pytest.mark.parametrize("scenario", ["offset", "wobble", "growth", "gap"])
@pytest.mark.parametrize("last_day", ["2027-01-21", "2027-01-24"])
def test_hidden_value_cannot_be_found_by_subtracting(scenario: Scenario, last_day: str) -> None:
    period = {"period_from": "2027-01-21", "period_to": last_day}
    dates = [date(2027, 1, day) for day in range(21, int(last_day[-2:]) + 1)]
    for choice in (
        {"product_group": "comparison"},
        {"product_group": "promo"},
        {"product_group": "non_promo"},
        {"product_codes": KNITS},
        {"product_codes": KNITS[:2]},
        {},
    ):
        result = ask(period | choice, scenario)
        seen = {row.row_key for row in result.rows if row.status == "ok"}
        with read_posong(scenario, AS_OF) as conn:
            products = experiment_products(conn, 1)
            conditions = ProductConditions.model_validate(period | choice)
            unseen = [p for p in _run.choose_products(products, conditions) if p.code not in seen]
            if "product_codes" in choice and "other_non_promo" not in seen:
                unseen += [p for p in products if p.role != "promo" and p.code not in KNITS]
            buyers = count_buyers(conn, 1, dates, [p.id for p in unseen])

        assert "total" not in seen or all(n >= 5 for n in buyers.values()), (choice, buyers)


@pytest.mark.usefixtures("reader")
@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"period_to": "2027-01-28"}, "끝일을 2027-01-27까지로"),
        ({"period_from": "2027-01-20"}, "2027-01-21부터 2027-02-03까지"),
        ({"period_to": "2027-02-04"}, "2027-01-21부터 2027-02-03까지"),
        ({"product_codes": ["PRD-99999", KNITS[0]]}, "`PRD-99999`는 없는 상품"),
    ],
)
def test_wrong_input_says_how_to_fix_it(change: dict[str, Any], message: str) -> None:
    result = ask(WEEK | change)

    assert result.status == "invalid_input"
    assert message in (result.next_action or "")
    assert change.items() <= result.conditions.items()


@pytest.mark.usefixtures("reader")
@pytest.mark.parametrize("group", [None, "promo", "comparison"])
def test_experiment_not_approved_yet_is_a_failure(group: str | None) -> None:
    before_approval = datetime(2027, 1, 19, 10, tzinfo=KST)

    result = ask(WEEK | {"product_group": group}, as_of=before_approval)

    # 승인 전에는 행사 상품 목록이 비어 있다. '상품이 없다'고 답하면 안 된다.
    assert result.status == "query_failed"


@pytest.mark.usefixtures("reader")
def test_query_stops_after_five_seconds() -> None:
    limits: list[Any] = []

    def read(conn: psycopg.Connection, _: ProductConditions) -> ToolResult:
        limits.append(conn.execute("show statement_timeout").fetchone())
        return PRODUCT_SALES_COMPARISON

    _run.run_tool(
        read, allowed=tuple(WEEK), scenario="offset", as_of=AS_OF, query_no=1, params=WEEK
    )

    assert limits == [("5s",)]


def test_customer_of_two_products_is_counted_once(changed: psycopg.Connection) -> None:
    set_as_of(changed, AS_OF)
    dates = [date(2027, 1, day) for day in range(21, 28)]
    ids = [p.id for p in experiment_products(changed, 1) if p.role != "promo"]

    row = compare_sales(changed, 1, dates, dates[-1], {"total": ids})["total"]

    assert count_buyers(changed, 1, dates, ids) == row.customers


# 아래는 DB 없이 본다.


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"entry_path": "search"}, "나머지를 빼고"),
        ({"product_code": KNITS[0]}, "나머지를 빼고"),
        ({"product_group": "knit"}, "product_group 칸"),
        ({"period_from": None}, "period_from 칸"),
        ({"product_codes": KNITS[0]}, "product_codes 칸"),
        ({"product_codes": []}, "하나 이상"),
        ({"product_codes": KNITS, "product_group": "promo"}, "가운데 하나만"),
        ({"period_from": "2027-01-28"}, "시작일이 끝일보다"),
    ],
)
def test_wrong_input_is_refused_before_reading(
    monkeypatch: pytest.MonkeyPatch, change: dict[str, Any], message: str
) -> None:
    monkeypatch.setattr(_run, "read_posong", None)  # 부르면 오류가 나 query_failed가 된다.

    result = ask(WEEK | change)

    assert result.status == "invalid_input"
    assert message in (result.next_action or "")


@pytest.mark.parametrize(
    "change",
    [
        {"product_codes": ["CUS-0000001", "PRD-99999"]},
        {"product_codes": "CUS-0000001"},
        {"product_group": "CUS-0000001"},
        {"period_from": "CUS-0000001"},
        {"size_code": "CUS-0000001"},
        {"CUS-0000001": 1},
    ],
    ids=str,
)
def test_customer_number_is_not_echoed(
    monkeypatch: pytest.MonkeyPatch, change: dict[str, Any]
) -> None:
    monkeypatch.setattr(_run, "read_posong", MagicMock())
    monkeypatch.setattr(sales_tool, "experiment_products", lambda *_: [])
    days = [ExperimentDay(date(2027, 1, day), True, True, []) for day in range(21, 28)]
    monkeypatch.setattr(sales_tool, "sales_days", lambda *_: days)

    result = ask(WEEK | change)

    assert result.status == "invalid_input"
    assert "CUS" not in result.model_dump_json()
    assert result.conditions["period_to"] == "2027-01-27"


@pytest.mark.parametrize(
    ("errors", "status", "calls"),
    [
        ([psycopg.OperationalError("끊김")], "ok", 2),
        ([psycopg.OperationalError("끊김")] * 2, "query_failed", 2),
        ([psycopg.errors.QueryCanceled("5초 넘음")] * 2, "query_failed", 2),
        ([psycopg.errors.InsufficientPrivilege("권한")], "permission_denied", 1),
    ],
    ids=["한 번 실패", "두 번 실패", "시간 초과", "권한 없음"],
)
def test_failures_are_told_apart_from_nothing(
    monkeypatch: pytest.MonkeyPatch, errors: list[Exception], status: str, calls: int
) -> None:
    seen: list[ProductConditions] = []

    def read(_: psycopg.Connection, conditions: ProductConditions) -> ToolResult:
        seen.append(conditions)
        if len(seen) <= len(errors):
            raise errors[len(seen) - 1]
        return PRODUCT_SALES_COMPARISON

    monkeypatch.setattr(_run, "read_posong", MagicMock())
    result = _run.run_tool(
        read, allowed=tuple(WEEK), scenario="offset", as_of=AS_OF, query_no=1, params=WEEK
    )

    assert (result.status, len(seen)) == (status, calls)
    if status != "ok":
        assert (result.rows, result.gaps) == ([], None)
        assert result.conditions["period_to"] == "2027-01-27"


def test_no_as_of_reads_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_run, "read_posong", None)

    result = product_sales("offset", None, 1, 1, WEEK)

    assert (result.status, result.as_of) == ("query_failed", None)
    assert "기준 시각이 없어" in (result.next_action or "")


def picked(
    buyers: dict[str, tuple[int, int]], unseen: tuple[int, int] = (9, 9), others: bool = False
) -> tuple[list[tuple[str, str]], str | None, list[list[str]]]:
    """줄마다 산 고객 수(A, B)를 받아 줄과 안내를 돌려준다. 차이는 적은 순서대로 커진다."""
    sales = {
        key: ComparedRow(Comparison(0, 0, diff), {"A": a, "B": b})
        for diff, (key, (a, b)) in enumerate(buyers.items())
    }
    codes = [key for key in buyers if key.startswith("PRD-")]
    counted: list[list[str]] = []

    def count(products: list[Product]) -> dict[str, int]:
        counted.append([p.code for p in products])
        return {"A": unseen[0], "B": unseen[1]}

    chosen = [Product(i, code, code, None) for i, code in enumerate(codes)]
    rest = [Product(99, "나머지", "나머지", None)] if others else []
    rows, guide = pick_rows(chosen, rest, sales, count, top="total", unit="원")
    return [(row.row_key, row.status) for row in rows], guide, counted


def test_one_more_product_is_hidden_when_the_rest_is_small() -> None:
    # 1번만 가리면 합계에서 2, 3, 4번을 빼 1번의 A그룹 값을 알 수 있다.
    rows, guide, counted = picked(
        {"total": (30, 90), "PRD-1": (3, 9), "PRD-2": (0, 6), "PRD-3": (9, 9), "PRD-4": (8, 70)},
        unseen=(3, 9),
    )

    assert rows == [
        ("total", "ok"),
        ("PRD-2", "ok"),
        ("PRD-3", "ok"),
        # A그룹이 0명인 2번이 아니라, 한 명이라도 산 상품 가운데 가장 적은 4번을 가린다.
        ("PRD-1", "low_count"),
        ("PRD-4", "low_count"),
    ]
    assert guide is not None and "비웠습니다" in guide
    assert counted == [["PRD-1"], ["PRD-1", "PRD-4"]]


@pytest.mark.parametrize("small", ["total", "other_non_promo"])
def test_total_and_others_are_hidden_together(small: str) -> None:
    buyers = {"total": (9, 9), "PRD-1": (9, 9), "PRD-2": (8, 8), "other_non_promo": (9, 9)}
    rows, _, counted = picked(buyers | {small: (2, 9)}, unseen=(2, 9), others=True)

    assert dict(rows)["total"] == dict(rows)["other_non_promo"] == "low_count"
    # 보이는 상품을 모두 더해 합계를 알아내지 못하게 상품도 하나 가린다.
    assert dict(rows)["PRD-2"] == "low_count"
    assert counted[0] == ["나머지"]


def test_small_products_do_not_take_a_place_in_the_order() -> None:
    buyers = {f"PRD-{i:02}": (1, 9) if i < 4 else (9, 9) for i in range(1, 15)}

    rows, guide, _ = picked({"total": (99, 99)} | buyers)

    assert [key for key, _ in rows] == ["total", *(f"PRD-{i:02}" for i in range(4, 14))]
    assert guide == (
        "상품 4개를 생략했습니다. 많이 줄어든 상품부터 10개만 적었습니다. "
        "생략한 상품 가운데 3개는 고객이 적어 순서에 넣지 않았습니다."
    )
