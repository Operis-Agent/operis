from datetime import datetime
from typing import Any
from unittest.mock import MagicMock

import psycopg
import pytest
from test_tool_result import check_stock, check_tool_result

from operis.contracts.tool_result import KST, ResultRow, ToolResult
from operis.contracts.tool_result_fakes import STOCK_NON_PROMO, STOCK_SOLD_OUT
from operis.data_access.posong.connection import Scenario
from operis.data_access.posong.products import Product
from operis.data_access.posong.stock_records import Option, Stockout
from operis.data_access.tools import _run
from operis.data_access.tools.stock import pick_stock_rows, stock

AS_OF = datetime(2027, 1, 28, 7, tzinfo=KST)
NINE = datetime(2027, 1, 28, 9, tzinfo=KST)
WEEK: dict[str, Any] = {
    "period_from": "2027-01-21",
    "period_to": "2027-01-27",
    "product_group": "non_promo",
}
KNIT = WEEK | {"product_group": None, "product_codes": ["PRD-00163"]}
ENDED = "2027-01-27T08:00:00+09:00"


def ask(
    params: dict[str, Any], scenario: Scenario = "offset", as_of: datetime = AS_OF
) -> ToolResult:
    result = stock(scenario, as_of, 1, 1, params)
    (check_stock if result.status == "ok" else check_tool_result)(result)
    return result


def value(row: ResultRow, name: str) -> Any:
    assert row.values is not None
    return row.values[name]


def ends(result: ToolResult) -> list[str | None]:
    return [stockout["ended_at"] for row in result.rows for stockout in value(row, "stockouts")]


@pytest.mark.usefixtures("reader")
@pytest.mark.parametrize(
    ("scenario", "fake"),
    [("offset", STOCK_NON_PROMO), ("wobble", STOCK_SOLD_OUT)],
    ids=["품절 없음", "품절"],
)
def test_real_result_equals_fake(scenario: Scenario, fake: ToolResult) -> None:
    params = WEEK | {"period_to": fake.conditions["period_to"]}

    assert stock(scenario, fake.as_of, 1, fake.query_no, params) == fake


@pytest.mark.usefixtures("reader")
def test_restock_is_seen_only_after_it_happened() -> None:
    eight = datetime(2027, 1, 27, 8, tzinfo=KST)

    assert ends(ask(KNIT, "wobble", eight.replace(hour=7, minute=59))) == [None]
    assert ends(ask(KNIT, "wobble", eight)) == [ENDED]


@pytest.mark.usefixtures("reader")
@pytest.mark.parametrize(
    ("first", "last", "found"),
    [
        ("25", "25", []),
        ("26", "26", [ENDED]),  # 그날 시작했다
        ("27", "27", [ENDED]),  # 전날 시작해 그날 풀렸다
        ("28", "28", []),
    ],
)
def test_only_stockouts_in_the_period_are_given(first: str, last: str, found: list[str]) -> None:
    period = {"period_from": f"2027-01-{first}", "period_to": f"2027-01-{last}"}

    assert ends(ask(KNIT | period, "wobble", NINE)) == found


def test_stockout_that_ended_at_midnight_is_not_of_the_next_day(
    changed: psycopg.Connection,
) -> None:
    changed.execute("""
        insert into wms.stockout_periods (stockout_id, sku_id, started_at, ended_at)
        select 999999, min(sku_id), '2027-01-22 10:00+09', '2027-01-23 00:00+09'
        from catalog.skus join catalog.products using (product_id)
        where product_code = 'PRD-00163'
    """)

    day = {"period_from": "2027-01-23", "period_to": "2027-01-23"}
    assert ends(ask(KNIT | day)) == []
    assert len(ends(ask(KNIT | day | {"period_from": "2027-01-22"}))) == 1


@pytest.mark.usefixtures("reader")
def test_size_narrows_products_and_stockouts() -> None:
    knits = WEEK | {"product_group": "comparison"}

    medium = ask(knits | {"size_code": "M"}, "wobble", NINE)
    large = ask(knits | {"size_code": "L"}, "wobble", NINE)
    small = ask(knits | {"size_code": "S"}, "wobble", NINE)

    assert (ends(medium), ends(large)) == ([ENDED], [])
    assert {tuple(value(row, "stock_by_size")) for row in medium.rows} == {("M",)}
    # 비교 니트 8개 가운데 3개는 S 사이즈가 없다.
    assert small.conditions["product_count"] == len(small.rows) == 5
    assert "3개는 그 사이즈가 없어 뺐습니다" in (small.next_action or "")


@pytest.mark.usefixtures("reader")
def test_omitted_products_are_clear_only_for_the_asked_size() -> None:
    # PRD-00163은 M만 품절이라, L로 물으면 생략한 상품에 든다.
    result = ask(WEEK | {"size_code": "L"}, "wobble", NINE)

    assert "PRD-00163" not in {row.row_key for row in result.rows}
    assert "95개는 이 기간에 L 사이즈의 품절이 없었습니다" in (result.next_action or "")


@pytest.mark.usefixtures("reader")
def test_today_can_be_asked_before_the_day_is_over() -> None:
    assert ask(KNIT | {"period_to": "2027-01-28"}).status == "ok"


@pytest.mark.usefixtures("reader")
@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"period_to": "2027-01-29"}, "끝일을 2027-01-28까지로"),
        ({"period_from": "2027-01-20"}, "2027-01-21부터 2027-02-03까지"),
        ({"product_codes": ["PRD-99999"]}, "`PRD-99999`는 없는 상품"),
        ({"size_code": "270"}, "L, M, XL 가운데 하나"),
        ({"size_code": ""}, "L, M, XL 가운데 하나"),
    ],
)
def test_wrong_input_says_how_to_fix_it(change: dict[str, Any], message: str) -> None:
    result = ask(KNIT | change)

    assert result.status == "invalid_input"
    assert message in (result.next_action or "")


@pytest.mark.usefixtures("reader")
def test_experiment_not_approved_yet_is_a_failure() -> None:
    assert ask(WEEK, as_of=datetime(2027, 1, 19, 10, tzinfo=KST)).status == "query_failed"


@pytest.mark.usefixtures("reader")
def test_customer_number_in_size_is_not_echoed() -> None:
    assert ask(KNIT | {"size_code": "CUS-0000001"}).status == "invalid_input"


# 아래는 DB 없이 본다.


def test_failure_keeps_the_size_but_not_a_customer_number(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_run, "read_posong", MagicMock(side_effect=psycopg.OperationalError))

    asked = [ask(KNIT | {"size_code": size}) for size in ("FREE", "270", "CUS-0000001")]

    assert {result.status for result in asked} == {"query_failed"}
    assert [result.conditions["size_code"] for result in asked] == ["FREE", "270", None]


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"product_codes": None}, "하나를 반드시 넣어"),
        ({"size_code": ["M", "L"]}, "사이즈는 M처럼 하나만"),
        ({"entry_path": "search"}, "나머지를 빼고"),
    ],
)
def test_wrong_input_is_refused_before_reading(change: dict[str, Any], message: str) -> None:
    result = ask(KNIT | change)

    assert result.status == "invalid_input"
    assert message in (result.next_action or "")


def test_colors_of_a_size_are_added_unless_one_is_unknown() -> None:
    products = [Product(1, "PRD-1", "", None), Product(2, "PRD-2", "", None)]
    options = [Option(1, "M", 0), Option(1, "M", 7), Option(2, "M", 7), Option(2, "M", None)]

    rows, _ = pick_stock_rows(products, options, [])

    assert {row.row_key: value(row, "stock_by_size") for row in rows} == {
        "PRD-1": {"M": 7},
        "PRD-2": {"M": None},
    }


def test_known_stockout_is_told_even_when_another_option_is_unknown() -> None:
    options = [Option(1, "M", 0), Option(1, "L", None)]
    stockouts = [Stockout(1, "BLACK", "M", AS_OF, None)]

    rows, guides = pick_stock_rows([Product(1, "PRD-1", "", None)], options, stockouts)

    assert len(value(rows[0], "stockouts")) == 1
    assert "PRD-1에는 재고 기록이 없는 옵션" in " ".join(guides)


def test_product_without_options_is_unknown() -> None:
    rows, guides = pick_stock_rows([Product(1, "PRD-1", "", None)], [], [])

    assert value(rows[0], "stockouts") is None
    assert "PRD-1" in " ".join(guides)


def test_omitted_products_are_not_called_clear_when_they_are_not() -> None:
    # 품절 11개, 모름 2개, 품절 없음 3개. 번호가 앞선 상품이 품절이 없던 상품이다.
    products = [Product(n, f"PRD-{n:05}", "", None) for n in range(1, 17)]
    options = [Option(p.id, "M", None if p.id in (4, 5) else 3) for p in products]
    stockouts = [Stockout(n, "BLACK", "M", AS_OF, None) for n in range(6, 17)]

    rows, guides = pick_stock_rows(products, options, stockouts)

    assert [row.row_key for row in rows] == [f"PRD-{n:05}" for n in range(6, 16)]
    text = " ".join(guides)
    assert "상품 6개를 생략했습니다. 그 가운데 3개는 이 기간에 품절이 없었습니다." in text
    assert "생략한 PRD-00016에는 품절이 있었습니다" in text
    assert "PRD-00004, PRD-00005에는 재고 기록이 없는" in text
