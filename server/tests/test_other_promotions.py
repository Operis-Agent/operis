from datetime import datetime
from typing import Any

import psycopg
import pytest
from test_tool_result import check_other_promotions, check_tool_result

from operis.contracts.tool_result import KST, ToolResult
from operis.contracts.tool_result_fakes import OTHER_PROMOTIONS_BOOTS, OTHER_PROMOTIONS_NONE
from operis.data_access.posong.connection import Scenario
from operis.data_access.tools.other_promotions import other_promotions

AS_OF = datetime(2027, 1, 28, 7, tzinfo=KST)
WEEK: dict[str, Any] = {
    "period_from": "2027-01-21",
    "period_to": "2027-01-27",
    "product_group": "non_promo",
}
BOOTS = ["PRD-00031", "PRD-00070", "PRD-00135", "PRD-00145", "PRD-00171"]
BOOT = WEEK | {"product_group": None, "product_codes": ["PRD-00171"]}


def ask(
    params: dict[str, Any], scenario: Scenario = "offset", as_of: datetime = AS_OF
) -> ToolResult:
    result = other_promotions(scenario, as_of, 1, 1, params)
    (check_other_promotions if result.status == "ok" else check_tool_result)(result)
    return result


def products_in(result: ToolResult) -> dict[str, Any]:
    return {row.row_key: (row.values or {})["product_codes"] for row in result.rows}


def days(first: str, last: str) -> dict[str, str]:
    return {"period_from": f"2027-01-{first}", "period_to": f"2027-01-{last}"}


def put_in(
    conn: psycopg.Connection,
    codes: list[str],
    starts_at: str,
    ends_at: str,
    code: str = "PRM-TEST",
) -> None:
    """행사에 상품을 그 기간만큼 넣는다."""
    conn.execute(
        """
        insert into marketing.promotion_products (promotion_id, product_id, valid_from, valid_to)
        select m.promotion_id, p.product_id, %s, %s
        from marketing.promotions m, catalog.products p
        where m.promotion_code = %s and p.product_code = any(%s)
        """,
        [starts_at, ends_at, code, codes],
    )


def add_promotion(
    conn: psycopg.Connection,
    starts_at: str,
    ends_at: str,
    codes: list[str],
    *,
    code: str = "PRM-TEST",
    name: str = "시험 행사",
    stopped_at: str | None = None,
) -> None:
    """시연 DB에는 실험과 겹친 행사가 없어 넣는다. stopped_at이 있으면 그때 멈춘다."""
    row = conn.execute(
        """
        insert into marketing.promotions
            (promotion_code, campaign_id, name, objective, promotion_type, starts_at, ends_at)
        values (%s, 1, %s, '시험', 'other', %s, %s) returning promotion_id
        """,
        [code, name, starts_at, ends_at],
    ).fetchone()
    assert row is not None
    conn.execute(
        """
        insert into marketing.promotion_status_periods (promotion_id, valid_from, valid_to, status)
        values (%(id)s, %(start)s::timestamptz - interval '2 days', %(start)s, 'planned'),
               (%(id)s, %(start)s, %(stop)s, 'active'),
               (%(id)s, %(stop)s, null, %(last)s)
        """,
        {
            "id": row[0],
            "start": starts_at,
            "stop": stopped_at or ends_at,
            "last": "paused" if stopped_at else "ended",
        },
    )
    put_in(conn, codes, starts_at, ends_at, code)


@pytest.mark.usefixtures("reader")
def test_real_result_equals_fake() -> None:
    # 비행사 상품 PRD-00001, PRD-00010, PRD-00020의 행사는 1.21 0시 정각에 끝났다.
    asked = other_promotions("offset", AS_OF, 1, OTHER_PROMOTIONS_NONE.query_no, WEEK)

    assert asked == OTHER_PROMOTIONS_NONE


def test_practice_06_equals_fake(changed: psycopg.Connection) -> None:
    add_promotion(
        changed,
        "2027-01-28 00:00+09",
        "2027-02-04 00:00+09",
        BOOTS,
        code="PRM-PRACTICE-06",
        name="겨울 신발 모아 보기",
    )
    fake = OTHER_PROMOTIONS_BOOTS

    asked = WEEK | {"period_to": fake.conditions["period_to"]}
    assert other_promotions("offset", fake.as_of, 1, fake.query_no, asked) == fake


@pytest.mark.usefixtures("reader")
@pytest.mark.parametrize("scenario", ["offset", "wobble", "growth", "gap"])
def test_this_promotion_is_not_another_one(scenario: Scenario) -> None:
    result = ask(WEEK | {"product_group": "promo"}, scenario)

    assert (result.status, result.rows) == ("ok", [])


def test_unknown_own_promotion_is_a_failure(changed: psycopg.Connection) -> None:
    changed.execute("update experiment.experiments set promotion_id = null")

    assert ask(WEEK).status == "query_failed"


@pytest.mark.parametrize(
    ("first", "last", "found"),
    [("21", "22", False), ("22", "23", True), ("26", "26", True), ("27", "27", False)],
)
def test_only_promotions_open_in_the_period_are_given(
    changed: psycopg.Connection, first: str, last: str, found: bool
) -> None:
    # 새벽에 끝나, 한국 시각의 0시부터 세지 않으면 마지막 날을 놓친다.
    add_promotion(changed, "2027-01-23 00:00+09", "2027-01-26 03:00+09", ["PRD-00171"])

    assert bool(ask(BOOT | days(first, last)).rows) is found


def test_stopped_promotion_is_given_only_while_it_was_open(changed: psycopg.Connection) -> None:
    add_promotion(
        changed,
        "2027-01-22 00:00+09",
        "2027-02-04 00:00+09",
        ["PRD-00171"],
        stopped_at="2027-01-24 00:00+09",
    )

    assert products_in(ask(BOOT | days("23", "27"))) == {"PRM-TEST": ["PRD-00171"]}
    assert ask(BOOT | days("24", "27")).rows == []


def test_promotion_is_seen_only_after_it_started(changed: psycopg.Connection) -> None:
    add_promotion(changed, "2027-01-28 09:00+09", "2027-02-04 00:00+09", ["PRD-00171"])
    today = BOOT | {"period_to": "2027-01-28"}

    assert ask(today, as_of=AS_OF.replace(hour=8, minute=59)).rows == []
    assert products_in(ask(today, as_of=AS_OF.replace(hour=9))) == {"PRM-TEST": ["PRD-00171"]}


def test_product_is_given_only_while_it_was_in_the_open_promotion(
    changed: psycopg.Connection,
) -> None:
    add_promotion(
        changed,
        "2027-01-22 00:00+09",
        "2027-02-04 00:00+09",
        BOOTS[2:3],
        stopped_at="2027-01-25 00:00+09",
    )
    put_in(changed, BOOTS[:1], "2027-01-22 00:00+09", "2027-01-23 00:00+09")
    # 행사가 멈춘 뒤에 들어갔다.
    put_in(changed, BOOTS[1:2], "2027-01-25 00:00+09", "2027-01-28 00:00+09")

    assert products_in(ask(WEEK)) == {"PRM-TEST": [BOOTS[0], BOOTS[2]]}
    assert products_in(ask(WEEK | days("23", "27"))) == {"PRM-TEST": [BOOTS[2]]}


def test_only_asked_products_are_given(changed: psycopg.Connection) -> None:
    add_promotion(changed, "2027-01-22 00:00+09", "2027-02-04 00:00+09", BOOTS)

    result = ask(BOOT | {"product_codes": ["PRD-00171", "PRD-00163"]})

    assert products_in(result) == {"PRM-TEST": ["PRD-00171"]}
    assert set(result.product_names or {}) == {"PRD-00171", "PRD-00163"}


def test_product_taken_out_and_put_back_is_given_once(changed: psycopg.Connection) -> None:
    add_promotion(changed, "2027-01-22 00:00+09", "2027-02-04 00:00+09", [])
    put_in(changed, ["PRD-00171"], "2027-01-22 00:00+09", "2027-01-23 00:00+09")
    put_in(changed, ["PRD-00171"], "2027-01-25 00:00+09", "2027-02-04 00:00+09")

    assert products_in(ask(BOOT)) == {"PRM-TEST": ["PRD-00171"]}


def test_omitted_products_are_counted(changed: psycopg.Connection) -> None:
    codes = [f"PRD-{n:05}" for n in range(1, 14) if n != 6]
    add_promotion(changed, "2027-01-22 00:00+09", "2027-02-04 00:00+09", codes)

    result = ask(WEEK)

    (shown,) = products_in(result).values()
    assert shown == codes[:10]
    assert "PRM-TEST에 든 상품 2개를 생략했습니다" in (result.next_action or "")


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
    result = ask(BOOT | change)

    assert result.status == "invalid_input"
    assert message in (result.next_action or "")


@pytest.mark.usefixtures("reader")
def test_experiment_not_approved_yet_is_a_failure() -> None:
    assert ask(WEEK, as_of=datetime(2027, 1, 19, 10, tzinfo=KST)).status == "query_failed"


# 아래는 DB 없이 본다.


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"product_codes": None}, "하나를 반드시 넣어"),
        ({"size_code": "M"}, "나머지를 빼고"),
    ],
)
def test_wrong_input_is_refused_before_reading(change: dict[str, Any], message: str) -> None:
    result = ask(BOOT | change)

    assert result.status == "invalid_input"
    assert message in (result.next_action or "")
