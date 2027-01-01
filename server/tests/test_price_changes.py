from datetime import datetime
from typing import Any

import psycopg
import pytest
from test_other_promotions import add_promotion, days
from test_tool_result import check_price_changes, check_tool_result

from operis.contracts.tool_result import KST, ToolResult
from operis.contracts.tool_result_fakes import (
    PRICE_CHANGES_NONE,
    PRICE_CHANGES_PLANNED,
    PRICE_CHANGES_RAISED,
)
from operis.data_access.posong.connection import Scenario
from operis.data_access.posong.price_records import Discount, discount_changes
from operis.data_access.tools.price_changes import price_changes

AS_OF = datetime(2027, 1, 28, 7, tzinfo=KST)
WEEK: dict[str, Any] = {
    "period_from": "2027-01-21",
    "period_to": "2027-01-27",
    "product_group": "non_promo",
}
PROMO = WEEK | {"product_group": "promo"}
KNIT = WEEK | {"product_group": None, "product_codes": ["PRD-00056"]}
PROMO_KNIT = WEEK | {"product_group": None, "product_codes": ["PRD-00159"]}
STARTED = {
    "changed_at": "2027-01-21T00:00:00+09:00",
    "before": 0,
    "after": 15,
    "is_planned": True,
}


def ask(
    params: dict[str, Any], scenario: Scenario = "offset", as_of: datetime = AS_OF
) -> ToolResult:
    result = price_changes(scenario, as_of, 1, 1, params)
    (check_price_changes if result.status == "ok" else check_tool_result)(result)
    return result


def values_of(result: ToolResult) -> dict[str, Any]:
    (row,) = result.rows
    return row.values or {}


def set_price(
    conn: psycopg.Connection, codes: list[str], at: str, price: int, sizes: str = "%"
) -> None:
    """at부터 할인 전 가격을 바꾼다."""
    conn.execute(
        """
        with closed as (
            update catalog.sku_prices c set valid_to = %(at)s
            from catalog.skus s join catalog.products p using (product_id)
            where s.sku_id = c.sku_id and c.valid_to is null
              and p.product_code = any(%(codes)s) and s.size_code like %(sizes)s
            returning c.sku_id
        )
        insert into catalog.sku_prices (sku_id, valid_from, unit_price)
        select sku_id, %(at)s, %(price)s from closed
        """,
        {"at": at, "codes": codes, "price": price, "sizes": sizes},
    )


def set_discount(conn: psycopg.Connection, code: str, at: str, bps: int) -> None:
    """열려 있는 행사의 할인율을 at부터 바꾼다."""
    conn.execute(
        """
        with old as (
            select t.* from marketing.promotion_terms t
            join marketing.promotion_products x using (promotion_product_id)
            join catalog.products p using (product_id)
            where p.product_code = %(code)s and t.valid_from < %(at)s and t.valid_to > %(at)s
        ), closed as (
            update marketing.promotion_terms t set valid_to = %(at)s
            from old where t.term_id = old.term_id
            returning t.term_id
        )
        insert into marketing.promotion_terms
            (promotion_product_id, promotion_id, valid_from, valid_to,
             discount_type, discount_value)
        select promotion_product_id, promotion_id, %(at)s, old.valid_to, 'percent', %(bps)s
        from old join closed using (term_id)
        """,
        {"code": code, "at": at, "bps": bps},
    )


def add_discount(
    conn: psycopg.Connection,
    codes: list[str],
    starts_at: str,
    ends_at: str,
    value: int = 2000,
    kind: str = "percent",
    stopped_at: str | None = None,
) -> None:
    """이 기간에 할인하는 다른 행사를 넣는다."""
    add_promotion(conn, starts_at, ends_at, codes, stopped_at=stopped_at)
    conn.execute(
        """
        insert into marketing.promotion_terms
            (promotion_product_id, promotion_id, valid_from, valid_to,
             discount_type, discount_value)
        select x.promotion_product_id, x.promotion_id, x.valid_from, x.valid_to, %s, %s
        from marketing.promotion_products x join marketing.promotions m using (promotion_id)
        where m.promotion_code = 'PRM-TEST'
        """,
        [kind, value],
    )


@pytest.mark.usefixtures("reader")
def test_real_result_equals_fake() -> None:
    # 비행사 상품 PRD-00001과 PRD-00020의 20% 할인은 1.21 0시 정각에 끝나 실험 내내 값이 같았다.
    asked = price_changes("offset", AS_OF, 1, PRICE_CHANGES_NONE.query_no, WEEK)

    assert asked == PRICE_CHANGES_NONE


@pytest.mark.usefixtures("reader")
@pytest.mark.parametrize("scenario", ["offset", "wobble", "growth", "gap"])
def test_promotion_discount_is_planned_in_every_scenario(scenario: Scenario) -> None:
    assert ask(PROMO, scenario) == PRICE_CHANGES_PLANNED
    assert ask(WEEK | {"product_group": "comparison"}, scenario).rows == []


def test_practice_13_equals_fake(changed: psycopg.Connection) -> None:
    set_price(changed, ["PRD-00056"], "2027-01-27 00:00+09", 108_900)

    assert ask(WEEK) == PRICE_CHANGES_RAISED


def test_options_changed_alike_are_grouped(changed: psycopg.Connection) -> None:
    # PRD-00001은 색상이 두 가지다.
    set_price(changed, ["PRD-00001"], "2027-01-24 00:00+09", 317_900, sizes="M")
    set_price(changed, ["PRD-00001"], "2027-01-24 00:00+09", 300_000, sizes="%L")

    found = values_of(ask(WEEK))

    assert [(c["before"], c["after"], len(c["options"])) for c in found["unit_price_changes"]] == [
        (289_000, 300_000, 4),
        (289_000, 317_900, 2),
    ]
    assert found["unit_price"] == 300_000


@pytest.mark.parametrize(
    ("first", "last", "found"),
    [("21", "23", False), ("24", "24", True), ("21", "24", True), ("25", "27", False)],
)
def test_only_changes_in_the_period_are_given(
    changed: psycopg.Connection, first: str, last: str, found: bool
) -> None:
    # 세계시로는 1.23이라, 한국 시각의 0시부터 세지 않으면 하루 어긋난다.
    set_price(changed, ["PRD-00056"], "2027-01-24 00:00+09", 108_900)
    add_discount(changed, ["PRD-00171"], "2027-01-24 00:00+09", "2027-02-04 00:00+09")

    assert bool(ask(KNIT | days(first, last)).rows) is found
    boot = KNIT | {"product_codes": ["PRD-00171"]}
    assert bool(ask(boot | days(first, last)).rows) is found


def test_change_is_seen_only_after_it_happened(changed: psycopg.Connection) -> None:
    set_price(changed, ["PRD-00056"], "2027-01-25 00:00+09", 108_900)
    set_price(changed, ["PRD-00056"], "2027-01-28 09:00+09", 90_000)
    add_discount(changed, ["PRD-00056"], "2027-01-28 09:00+09", "2027-02-04 00:00+09")
    today = KNIT | {"period_to": "2027-01-28"}

    before = values_of(ask(today, as_of=AS_OF.replace(hour=8, minute=59)))
    after = values_of(ask(today, as_of=AS_OF.replace(hour=9)))

    assert [c["after"] for c in before["unit_price_changes"]] == [108_900]
    assert (before["unit_price"], before["discount_rate"]) == (108_900, 0)
    assert before["discount_changes"] == []
    assert [c["after"] for c in after["unit_price_changes"]] == [108_900, 90_000]
    assert (after["unit_price"], after["discount_rate"]) == (90_000, 20)


def test_end_of_a_discount_is_seen_only_after_it_ended(changed: psycopg.Connection) -> None:
    add_discount(
        changed,
        ["PRD-00056"],
        "2027-01-22 00:00+09",
        "2027-02-04 00:00+09",
        stopped_at="2027-01-28 09:00+09",
    )
    today = KNIT | {"period_to": "2027-01-28"}

    before = values_of(ask(today, as_of=AS_OF.replace(hour=8, minute=59)))
    after = values_of(ask(today, as_of=AS_OF.replace(hour=9)))

    assert ([c["after"] for c in before["discount_changes"]], before["discount_rate"]) == ([20], 20)
    assert ([c["after"] for c in after["discount_changes"]], after["discount_rate"]) == ([20, 0], 0)


def test_promotion_starting_at_another_rate_is_a_price_error(changed: psycopg.Connection) -> None:
    changed.execute(
        """
        update marketing.promotion_terms t set discount_value = 1000
        from marketing.promotion_products x join catalog.products p using (product_id)
        where x.promotion_product_id = t.promotion_product_id
          and p.product_code = 'PRD-00159' and t.valid_from = '2027-01-21 00:00+09'
        """
    )

    assert values_of(ask(PROMO_KNIT))["discount_changes"] == [
        STARTED | {"after": 10, "is_planned": False}
    ]


def test_other_discount_on_a_promotion_product_is_a_price_error(
    changed: psycopg.Connection,
) -> None:
    set_discount(changed, "PRD-00159", "2027-01-23 10:00+09", 5050)
    set_discount(changed, "PRD-00159", "2027-01-23 12:00+09", 1500)

    found = values_of(ask(PROMO_KNIT))

    # 승인한 15%로 바로잡은 것도 행사 기간대로 시작한 할인은 아니다.
    assert found["discount_changes"] == [
        STARTED,
        {
            "changed_at": "2027-01-23T10:00:00+09:00",
            "before": 15,
            "after": 50.5,
            "is_planned": False,
        },
        {
            "changed_at": "2027-01-23T12:00:00+09:00",
            "before": 50.5,
            "after": 15,
            "is_planned": False,
        },
    ]
    assert found["discount_rate"] == 15


@pytest.mark.parametrize(
    ("promotion_ends", "is_planned"),
    [("2027-01-25 00:00+09", True), ("2027-02-04 00:00+09", False)],
)
def test_discount_ending_with_its_promotion_is_planned(
    changed: psycopg.Connection, promotion_ends: str, is_planned: bool
) -> None:
    # 실험은 2.3까지다. 프로모션이 실험보다 먼저 끝나도 정해진 할인이다.
    changed.execute(
        "update marketing.promotions set ends_at = %s where promotion_code = 'PRM-WK27-01'",
        [promotion_ends],
    )
    changed.execute(
        """
        update marketing.promotion_terms t set valid_to = '2027-01-25 00:00+09'
        from marketing.promotions m
        where m.promotion_id = t.promotion_id and m.promotion_code = 'PRM-WK27-01'
        """
    )

    found = values_of(ask(PROMO_KNIT))

    assert found["discount_changes"] == [
        STARTED,
        {
            "changed_at": "2027-01-25T00:00:00+09:00",
            "before": 15,
            "after": 0,
            "is_planned": is_planned,
        },
    ]
    assert found["discount_rate"] == 0


def test_stopped_promotion_ends_its_discount(changed: psycopg.Connection) -> None:
    add_discount(
        changed,
        ["PRD-00056"],
        "2027-01-22 00:00+09",
        "2027-02-04 00:00+09",
        stopped_at="2027-01-24 00:00+09",
    )

    found = values_of(ask(KNIT))

    # 비행사 상품에는 승인한 할인율이 없어 정해진 할인인지 모른다.
    assert [(c["before"], c["after"], c["is_planned"]) for c in found["discount_changes"]] == [
        (0, 20, None),
        (20, 0, None),
    ]
    assert found["discount_rate"] == 0


def test_unknown_own_promotion_is_a_failure_only_for_its_products(
    changed: psycopg.Connection,
) -> None:
    changed.execute("update experiment.experiments set promotion_id = null")

    assert ask(PROMO).status == "query_failed"
    assert ask(WEEK).status == "ok"


@pytest.mark.parametrize(
    ("starts_at", "ends_at"),
    [("2027-01-22", "2027-02-04"), ("2027-01-10", "2027-01-24")],
    ids=["기간 안에 시작", "기간 안에 끝남"],
)
def test_fixed_amount_discount_is_a_failure_not_nothing(
    changed: psycopg.Connection, starts_at: str, ends_at: str
) -> None:
    add_discount(
        changed, ["PRD-00056"], f"{starts_at} 00:00+09", f"{ends_at} 00:00+09", 5000, "fixed"
    )

    assert ask(KNIT).status == "query_failed"


@pytest.mark.parametrize("starts_at", ["2027-01-10", "2027-01-28"], ids=["기간 내내", "기간 뒤"])
def test_fixed_amount_discount_fails_only_when_its_rate_is_needed(
    changed: psycopg.Connection, starts_at: str
) -> None:
    add_discount(
        changed, ["PRD-00056"], f"{starts_at} 00:00+09", "2027-02-04 00:00+09", 5000, "fixed"
    )

    result = ask(KNIT)
    assert (result.status, result.rows) == ("ok", [])

    # 가격이 바뀐 상품은 기준 시각의 할인율도 줘야 한다.
    set_price(changed, ["PRD-00056"], "2027-01-24 00:00+09", 1000)
    assert ask(KNIT).status == "query_failed"


def test_price_error_is_shown_first_and_omitted_products_are_named(
    changed: psycopg.Connection,
) -> None:
    codes = [f"PRD-{n:05}" for n in range(1, 12)]
    set_price(changed, codes, "2027-01-24 00:00+09", 1000)
    set_discount(changed, "PRD-00159", "2027-01-23 10:00+09", 5000)

    result = ask(WEEK | {"product_group": None, "product_codes": [*codes, "PRD-00159"]})

    assert [row.row_key for row in result.rows] == ["PRD-00159", *codes[:9]]
    assert "2개를 생략" in (result.next_action or "")
    assert "PRD-00010, PRD-00011도" in (result.next_action or "")


@pytest.mark.usefixtures("reader")
@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"period_to": "2027-01-29"}, "끝일을 2027-01-28까지로"),
        ({"period_from": "2027-01-20"}, "2027-01-21부터 2027-02-03까지"),
        ({"product_codes": ["PRD-99999"]}, "`PRD-99999`는 없는 상품"),
    ],
)
def test_wrong_input_says_how_to_fix_it(change: dict[str, Any], message: str) -> None:
    result = ask(KNIT | change)

    assert result.status == "invalid_input"
    assert message in (result.next_action or "")


@pytest.mark.usefixtures("reader")
def test_experiment_not_approved_yet_is_a_failure() -> None:
    assert ask(WEEK, as_of=datetime(2027, 1, 19, 10, tzinfo=KST)).status == "query_failed"


def test_reader_cannot_read_brand_share(conn: psycopg.Connection) -> None:
    conn.execute("set local role operis_reader")

    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        conn.execute("select brand_share_bps from marketing.promotion_terms")


# 아래는 DB 없이 본다.


@pytest.mark.parametrize(
    ("first", "last", "bps", "approved", "planned"),
    [
        (21, 31, 1500, 1500, [True, True]),
        (21, 31, 1000, 1500, [False, False]),
        (22, 31, 1500, 1500, [False, True]),
        (21, 30, 1500, 1500, [True, False]),
        (21, 31, 1500, None, [None, None]),
    ],
    ids=["승인한 대로", "다른 할인율", "늦게 시작", "일찍 끝남", "비행사 상품"],
)
def test_discount_is_planned_only_as_approved(
    first: int, last: int, bps: int, approved: int | None, planned: list[bool | None]
) -> None:
    def day(n: int) -> datetime:
        return datetime(2027, 1, n, tzinfo=KST)

    discount = Discount(day(first), day(last), bps)
    changes = discount_changes([discount], {day(first), day(last)}, approved, day(21), day(31))

    assert [(c.before, c.after) for c in changes] == [(0, bps), (bps, 0)]
    assert [c.is_planned for c in changes] == planned


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"product_codes": None}, "하나를 반드시 넣어"),
        ({"size_code": "M"}, "나머지를 빼고"),
    ],
)
def test_wrong_input_is_refused_before_reading(change: dict[str, Any], message: str) -> None:
    result = ask(KNIT | change)

    assert result.status == "invalid_input"
    assert message in (result.next_action or "")
