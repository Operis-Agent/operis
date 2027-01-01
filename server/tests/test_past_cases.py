from datetime import date, datetime
from typing import Any

import psycopg
import pytest
from psycopg.types.json import Jsonb
from test_document_search import check_past_cases

from operis.contracts.document_search import PastCase
from operis.contracts.document_search_fakes import PAST_CASES
from operis.contracts.tool_result import KST
from operis.data_access.posong.past_records import CurrentEvent, PastRecord
from operis.data_access.tools import _run
from operis.data_access.tools.past_cases import past_cases, to_case

AS_OF = datetime(2027, 1, 28, 7, tzinfo=KST)
SAVED = {"diff": 700, "ci": [-900, 2300]}

EVENT = CurrentEvent(
    slot_location="홈 첫 배너",
    discount_bps=1500,
    period_start=date(2027, 1, 21),
    period_end=date(2027, 2, 3),
    has_started=True,
    is_over=True,
    categories=["니트", "니트·가디건"],
)
RECORD = PastRecord(
    record_code="REC-TEST",
    event_name="지난 행사",
    period_start=date(2026, 1, 15),
    period_end=date(2026, 1, 28),
    slot_location="홈 첫 배너",
    product_group="니트·가디건",
    discount_bps=1500,
    decision="keep",
    decision_reason=None,
    metrics={"unit": "고객 1인당 결제액(원)", "total": SAVED},
    security_level="대외비",
)


def ask(as_of: datetime = AS_OF) -> list[PastCase]:
    result = past_cases("offset", as_of, 1, 1)
    check_past_cases(result)
    return [PastCase.model_validate(row.values) for row in result.rows]


def add_record(conn: psycopg.Connection, **changes: Any) -> None:
    """찾아야 하는 기록에서 changes만 바꿔 넣는다."""
    values = {
        "record_code": "REC-TEST",
        "event_name": "지난 행사",
        "period_start": "2026-10-01",
        "period_end": "2026-10-14",
        "past_decision": "keep",
        "metrics": Jsonb({}),
        "as_of_at": "2026-10-15 06:00+09",
        "status": "confirmed",
        "confirmed_by": "marketer.kim",
        "confirmed_at": "2026-10-15 14:00+09",
    } | changes
    conn.execute(
        f"insert into experiment.promotion_records ({', '.join(values)})"  # pyright: ignore[reportArgumentType]
        f" values ({', '.join(['%s'] * len(values))})",
        list(values.values()),
    )


@pytest.mark.usefixtures("reader")
def test_real_result_equals_fake() -> None:
    assert past_cases("offset", AS_OF, 1, PAST_CASES.query_no) == PAST_CASES


def test_comparison_products_do_not_decide_the_category(changed: psycopg.Connection) -> None:
    changed.execute(
        "update catalog.products set category_id ="
        " (select category_id from catalog.categories where name = '스니커즈')"
        " where product_id in"
        " (select product_id from experiment.experiment_products where role = 'comparison')"
    )

    assert past_cases("offset", AS_OF, 1, PAST_CASES.query_no) == PAST_CASES


def test_record_without_details_is_still_found(changed: psycopg.Connection) -> None:
    add_record(changed, past_decision_reason="")

    # 비슷한 기록이 먼저고, 그다음은 최근 행사가 먼저다.
    knit, added, sneakers = ask()

    assert (knit.record_code, sneakers.record_code) == ("REC-2026-01-KNIT", "REC-2026-03-SNEAKERS")
    assert (added.record_code, added.decision_reason, added.metrics) == ("REC-TEST", None, [])
    assert [(d.field, d.past) for d in added.differences] == [("season", "가을")]


@pytest.mark.parametrize(
    "changes",
    [
        {"past_decision": None},
        {"status": "ai_draft", "confirmed_by": None, "confirmed_at": None},
        {"confirmed_at": "2027-01-28 07:01+09"},
        {"experiment_id": 1},
    ],
    ids=["결정 전", "초안", "기준 시각 뒤에 확인", "Operis로 실험한 행사"],
)
def test_records_that_must_not_be_found(
    changed: psycopg.Connection, changes: dict[str, Any]
) -> None:
    add_record(changed, **changes)

    assert "REC-TEST" not in {case.record_code for case in ask()}


@pytest.mark.usefixtures("reader")
@pytest.mark.parametrize(
    ("as_of", "reason"),
    [
        (
            datetime(2027, 1, 20, 23, 59, tzinfo=KST),
            "이번 행사가 아직 시작하지 않아 견줄 결과가 없다.",
        ),
        (datetime(2027, 1, 21, tzinfo=KST), "이번 행사가 진행 중이라 기간이 다르다."),
    ],
    ids=["승인하고 시작 전", "시작한 때"],
)
def test_event_that_has_not_started_is_not_called_ongoing(as_of: datetime, reason: str) -> None:
    assert {metric.reason for case in ask(as_of) for metric in case.metrics} == {reason}


def add_draft(conn: psycopg.Connection, discount_bps: int) -> None:
    """할인율만 다른 새 설정안. 1.20 정오에 만들었고 승인하지 않았다."""
    conn.execute(
        "insert into experiment.experiment_versions"
        " (version_id, experiment_id, version_no, starts_at, ends_at, discount_bps,"
        "  created_by, created_at)"
        " select 99, experiment_id, 2, starts_at, ends_at, %s, created_by, '2027-01-20 12:00+09'"
        " from experiment.experiment_versions where version_id = 1",
        [discount_bps],
    )
    conn.execute(
        "insert into experiment.experiment_products"
        " select (jsonb_populate_record(x, '{\"version_id\": 99}')).*"
        " from experiment.experiment_products x where version_id = 1"
    )


def cancel_approval(conn: psycopg.Connection) -> None:
    conn.execute(
        "update experiment.experiment_versions set approval_cancelled_by = approved_by,"
        " approval_cancelled_at = '2027-01-20 11:00+09' where version_id = 1"
    )


def discounts(cases: list[PastCase]) -> set[str]:
    """이번 행사의 할인율로 견준 값."""
    return {d.current for case in cases for d in case.differences if d.field == "discount_rate"}


@pytest.mark.usefixtures("reader")
def test_plan_waiting_for_approval_is_compared() -> None:
    # 시연 DB의 설정안은 1.19 10시 15분에 만들고 10시 40분에 승인했다.
    waiting = ask(datetime(2027, 1, 19, 10, 30, tzinfo=KST))

    assert waiting == ask(datetime(2027, 1, 19, 10, 40, tzinfo=KST))
    assert discounts(waiting) == {"15%"}


@pytest.mark.parametrize(
    ("as_of", "expected"),
    [
        (datetime(2027, 1, 20, 11, 59, tzinfo=KST), "15%"),
        (datetime(2027, 1, 20, 12, tzinfo=KST), "30%"),
    ],
    ids=["새 설정안을 만들기 전", "만든 뒤"],
)
def test_latest_plan_is_used_after_the_approval_is_cancelled(
    changed: psycopg.Connection, as_of: datetime, expected: str
) -> None:
    cancel_approval(changed)
    add_draft(changed, 3000)

    assert discounts(ask(as_of)) == {expected}


def test_approved_plan_comes_before_a_newer_draft(changed: psycopg.Connection) -> None:
    add_draft(changed, 3000)

    assert discounts(ask()) == {"15%"}


def test_unapproved_plan_never_starts(changed: psycopg.Connection) -> None:
    cancel_approval(changed)

    # 승인하지 않은 채 시작일과 마지막 날이 지났다.
    for as_of in (AS_OF, datetime(2027, 2, 10, tzinfo=KST)):
        reasons = {metric.reason for case in ask(as_of) for metric in case.metrics}
        assert reasons == {"이번 행사가 아직 시작하지 않아 견줄 결과가 없다."}


@pytest.mark.usefixtures("reader")
def test_amounts_are_comparable_only_after_the_event_ends() -> None:
    # 마지막 날(2.3)은 다음 날 오전 6시에 마감한다.
    last_moment = datetime(2027, 2, 4, 5, 59, tzinfo=KST)

    during = [metric.comparable for case in ask(last_moment) for metric in case.metrics]
    after = [
        metric.comparable
        for case in ask(datetime(2027, 2, 4, 6, tzinfo=KST))
        for metric in case.metrics
    ]

    assert (during, after) == ([False] * 6, [True] * 6)


@pytest.mark.parametrize(
    ("record", "reason"),
    [
        (RECORD, None),
        (
            RECORD._replace(period_end=date(2026, 1, 21)),
            "그때는 7일, 이번은 14일이라 기간이 다르다.",
        ),
        (
            RECORD._replace(metrics={"unit": "매출(원)", "total": SAVED}),
            "그때와 이번의 지표가 뜻이 다르다.",
        ),
        (
            RECORD._replace(metrics={"total": SAVED}),
            "기록에 단위가 없어 같은 지표인지 알 수 없다.",
        ),
    ],
    ids=["같은 기간", "다른 기간", "다른 지표", "단위 없음"],
)
def test_why_an_amount_is_not_comparable(record: PastRecord, reason: str | None) -> None:
    (metric,) = to_case(record, EVENT).metrics

    assert (metric.name, metric.comparable, metric.reason) == ("all", reason is None, reason)


@pytest.mark.parametrize(
    ("current", "past", "shared"),
    [
        (["니트", "니트·가디건"], "니트·가디건", "니트"),
        (["니트·가디건"], "니트·가디건", "니트·가디건"),
        (["스니커즈"], "신발(스니커즈)", "스니커즈"),
        (["니트·가디건"], "신발(스니커즈)", None),
        # 모든 상품에 든 낱말은 니트뿐이라 가디건만 같으면 다른 상품군이다.
        (["니트", "니트·가디건"], "가디건", None),
        # 함께 든 낱말이 없으면 모두 견준다.
        (["니트", "패딩"], "패딩", "패딩"),
        # 일부만 같은 글자는 다른 분류다.
        (["패딩"], "롱패딩", None),
    ],
)
def test_category_is_matched_by_word(current: list[str], past: str, shared: str | None) -> None:
    case = to_case(RECORD._replace(product_group=past), EVENT._replace(categories=current))

    found = [s.value for s in case.similarities if s.field == "product_category"]
    assert (found, case.is_similar) == ([shared] if shared else [], shared is not None)


def test_unknown_condition_is_neither_same_nor_different() -> None:
    record = RECORD._replace(slot_location=None, product_group=None, discount_bps=None)

    case = to_case(record, EVENT)

    assert [shared.field for shared in case.similarities] == ["season"]
    assert (case.differences, case.is_similar) == ([], False)


@pytest.mark.parametrize(
    ("month", "season"),
    [
        (2, "겨울"),
        (3, "봄"),
        (5, "봄"),
        (6, "여름"),
        (8, "여름"),
        (9, "가을"),
        (11, "가을"),
        (12, "겨울"),
    ],
)
def test_season_follows_the_first_month(month: int, season: str) -> None:
    start = date(2026, month, 1)

    case = to_case(
        RECORD._replace(period_start=start), EVENT._replace(period_start=date(2025, 7, 1))
    )

    seasons = [d.past for d in case.differences if d.field == "season"]
    seasons += [s.value for s in case.similarities if s.field == "season"]
    assert seasons == [season]


def test_metric_without_a_difference_is_left_out() -> None:
    metrics = RECORD.metrics | {"promo": {"a": 100, "b": None, "diff": None}}

    case = to_case(RECORD._replace(metrics=metrics), EVENT)

    assert [metric.name for metric in case.metrics] == ["all"]


def test_discount_keeps_the_decimal() -> None:
    case = to_case(RECORD._replace(discount_bps=1250), EVENT)

    assert [(d.past, d.current) for d in case.differences] == [("12.5%", "15%")]


def test_no_record_is_told(changed: psycopg.Connection) -> None:
    changed.execute("set local session_replication_role = replica")
    changed.execute("delete from experiment.promotion_records")

    assert ask() == []


@pytest.mark.usefixtures("reader")
def test_unknown_experiment_is_a_failure_not_nothing() -> None:
    result = past_cases("offset", AS_OF, 999, 1)

    assert (result.status, result.rows) == ("query_failed", [])
    assert result.conditions == {"experiment_id": 999}


def test_no_as_of_reads_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_run, "read_posong", None)

    result = past_cases("offset", None, 1, 1)

    assert (result.status, result.as_of) == ("query_failed", None)
