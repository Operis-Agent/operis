"""기록 초안의 숫자를 모으고 저장하기. 기대값은 docs/evaluation/record-draft.md 1, 5절이다."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import replace
from datetime import date, datetime, timedelta
from typing import get_args

import psycopg
import pytest
from sqlalchemy import Connection
from sqlalchemy.orm import Session
from test_daily_check import KST, change_outside, conn, connection

from operis.contracts.tool_result import EntryPath, Gap
from operis.data_access.operis_db.orm import session_on
from operis.data_access.operis_db.record_drafts import (
    RecordDraft,
    SavedItems,
    save_draft,
    saved_items,
)
from operis.data_access.posong.connection import Scenario, set_as_of
from operis.data_access.posong.experiment_days import ExperimentDay
from operis.data_access.posong.products import experiment_products
from operis.data_access.posong.sales_metrics import sales_metrics
from operis.data_access.posong.view_metrics import compare_views
from operis.worker import record_draft
from operis.worker.record_draft import (
    DraftNumbers,
    MissingDaysError,
    _saved_reasons,
    _views_reason,
    collect_numbers,
)

__all__ = ["conn", "connection"]  # 점검 테스트의 fixture를 함께 쓴다.

AFTER_END = datetime(2027, 2, 4, 9, tzinfo=KST)

Collect = Callable[[], DraftNumbers]


@pytest.fixture
def collect(
    connection: Connection, conn: psycopg.Connection, monkeypatch: pytest.MonkeyPatch
) -> Collect:
    """되돌릴 연결 하나로 읽게 한다. 회사 DB는 읽기 전용 계정의 권한으로만 읽는다."""

    @contextmanager
    def read(_: Scenario, as_of: datetime) -> Iterator[psycopg.Connection]:
        with conn.transaction(force_rollback=True):
            set_as_of(conn, as_of)
            conn.execute("set local role operis_reader")
            yield conn

    def write(_: Scenario, as_of: datetime | None) -> Session:
        return session_on(connection, as_of)

    monkeypatch.setattr(record_draft, "read_posong", read)
    monkeypatch.setattr(record_draft, "operis_session", write)
    return lambda: collect_numbers("offset", 1, AFTER_END)


def won(numbers: DraftNumbers, metric: str) -> tuple[int, ...]:
    result = numbers.metrics[metric]
    return tuple(round(value) for value in (result["diff"], *result["ci"]))


def test_numbers_match_the_written_example(collect: Collect) -> None:
    numbers = collect()

    assert numbers.as_of_at == AFTER_END
    assert numbers.recommendation.choice == "hold"
    assert numbers.metrics["period"] == {"from": "2027-01-21", "to": "2027-02-03"}
    assert numbers.metrics["customers"] == {"a": 25_000, "b": 25_000}
    assert won(numbers, "promo") == (2997, 2544, 3450)
    assert won(numbers, "nonpromo") == (-3147, -4128, -2166)
    assert won(numbers, "total") == (-150, -1243, 943)
    assert numbers.rule.required_n_per_group == 21_971

    assert numbers.funnel is not None
    paths = numbers.funnel["entry_paths"]
    assert paths["promo"]["all"] == {"a": 9869, "b": 8431}
    assert paths["comparison"] | {"all": None, "other": None} == {
        "all": None,
        "home_banner": {"a": 717, "b": 4207},
        "search": {"a": 7219, "b": 7064},
        "list": {"a": 7069, "b": 7066},
        "other": None,
    }
    assert len(numbers.funnel["products"]) == 13

    empty = numbers.empty_reasons
    assert empty["entry_paths"] == (
        "1월 25일 13:00~16:30의 행동 기록이 빠져 유입 수가 실제보다 적음"
    )
    assert empty["excluded_days"] == "뺀 날 없음"
    assert not empty.keys() & {"results", "prices", "comparison_products", "detail_pages", "assets"}


@pytest.mark.parametrize("connection", ["gap"], indirect=True)
def test_missing_day_waits_until_its_record_is_confirmed(
    collect: Collect, conn: psycopg.Connection
) -> None:
    def confirm(stream: str) -> None:
        conn.execute(
            "insert into experiment.excluded_days"
            " (experiment_id, excluded_date, stream, reason, confirmed_by, confirmed_at)"
            " values (1, '2027-01-26', %s, '[예시]', 'test', '2027-02-04 08:00+09')",
            [stream],
        )

    confirm("assignment")  # 빠진 것은 주문이라 아직 기다린다
    with pytest.raises(MissingDaysError) as waiting:
        collect()
    assert waiting.value.days == [date(2027, 1, 26)]

    confirm("order")
    numbers = collect()
    assert numbers.empty_reasons["results"] == "1월 26일을 뺀 13일 기준"
    assert "excluded_days" not in numbers.empty_reasons
    # 행동 기록만 빠진 날은 기다리지 않고 이유만 적는다.
    assert "1월 25일 11:00~18:00" in numbers.empty_reasons["entry_paths"]


@pytest.mark.parametrize("connection", ["gap"], indirect=True)
def test_later_confirmation_is_not_used(collect: Collect, conn: psycopg.Connection) -> None:
    conn.execute(
        "insert into experiment.excluded_days"
        " (experiment_id, excluded_date, stream, reason, confirmed_by, confirmed_at)"
        " values (1, '2027-01-26', 'order', '[예시]', 'test', '2027-02-04 09:01+09')"
    )
    with pytest.raises(MissingDaysError):
        collect()


def test_promo_product_without_start_price_is_counted(
    collect: Collect, conn: psycopg.Connection
) -> None:
    conn.execute("set local session_replication_role = replica")
    conn.execute(
        "delete from catalog.sku_prices where sku_id in (select sku_id from catalog.skus"
        " where product_id = (select min(product_id) from experiment.experiment_products"
        " where role = 'promo'))"
    )
    conn.execute("set local session_replication_role = origin")

    assert collect().empty_reasons["prices"] == (
        "행사 상품 1개는 행사 시작 때의 가격 기록이 없어 기존 가격을 알 수 없음"
    )


def test_changed_condition_keeps_the_result_before_it(
    collect: Collect, conn: psycopg.Connection
) -> None:
    change_outside(conn, "price_error_fix", datetime(2027, 1, 25, 10, tzinfo=KST))
    change_outside(conn, "landing_page", datetime(2027, 1, 28, 10, tzinfo=KST))

    numbers = collect()

    # 기록에 보이는 고객 수로 판단해, 필요한 21,971명에 모자란 것도 이유에 든다.
    assert numbers.recommendation.hold_reasons == ("condition_changed", "not_enough_customers")
    assert numbers.metrics["customers"] == {"a": 18_719, "b": 18_781}
    assert numbers.metrics["period"]["to"] == "2027-01-27"
    # 2.4까지 들어온 환불이 반영돼, 1.28 아침에 본 값(metrics.md 6절)과는 조금 다르다.
    set_as_of(conn, AFTER_END)
    before = sales_metrics(conn, 1, date(2027, 1, 27)).comparisons["nonpromo", "cumulative"]
    assert numbers.metrics["nonpromo"]["diff"] == before.diff
    # 유입 수도 바뀌기 전날까지만 센다.
    until = date(2027, 1, 27)
    days = [until - timedelta(days=ago) for ago in range(7)]
    promo = [p.id for p in experiment_products(conn, 1) if p.role == "promo"]
    viewed = compare_views(conn, 1, days, until, {"all": (get_args(EntryPath), promo)})["all"]
    assert numbers.funnel is not None
    assert numbers.funnel["entry_paths"]["promo"]["all"] == {
        "a": viewed.customers["A"],
        "b": viewed.customers["B"],
    }
    assert numbers.empty_reasons["results"] == ("1월 28일에 조건이 바뀌어 1월 27일까지의 결과")
    assert "price_errors" not in numbers.empty_reasons


@pytest.mark.parametrize("hour", [0, 18])
def test_condition_changed_on_the_first_day_has_no_result(
    collect: Collect, conn: psycopg.Connection, hour: int
) -> None:
    change_outside(conn, "banner", datetime(2027, 1, 21, hour, tzinfo=KST))

    numbers = collect()

    assert numbers.recommendation.hold_reasons == ("condition_changed",)
    assert numbers.metrics.keys() == {"unit"}
    assert numbers.funnel is None
    reason = "1월 21일에 조건이 바뀌어 그 전날까지의 결과가 없음"
    assert numbers.empty_reasons["results"] == reason
    assert numbers.empty_reasons["entry_paths"] == reason


def test_change_after_the_end_is_ignored(collect: Collect, conn: psycopg.Connection) -> None:
    change_outside(conn, "banner", datetime(2027, 2, 4, 0, tzinfo=KST))

    assert collect().recommendation.hold_reasons == ("unclear",)


def test_saved_items_finds_what_was_left(session: Session) -> None:
    def items() -> SavedItems:
        with session.begin():
            return saved_items(session, 1)

    def run(*queries: str) -> None:
        with session.begin():
            for query in queries:
                session.connection().exec_driver_sql(query)

    # 시연 DB에 남은 것을 비우고 시작한다. 지우기를 막는 트리거를 잠시 끈다.
    run(
        "set local session_replication_role = replica",
        "delete from experiment.record_assets",
        "delete from experiment.decisions",
        "delete from experiment.removed_products",
        "delete from experiment.assignment_errors",
        "delete from experiment.daily_check_metrics",
        "delete from experiment.daily_checks",
        # 승인되지 않은 배너의 이미지는 남은 자료로 보지 않는다.
        "insert into experiment.record_assets (experiment_id, asset_type, banner_id, file_uri,"
        " saved_by) values (1, 'ab_banner', 999999, 'x', 'test')",
    )
    empty = SavedItems(None, False, False, False, False, False, False, False)
    assert items() == empty

    run(
        "insert into experiment.record_assets (experiment_id, asset_type, content_text, saved_by)"
        " values (1, 'detail_page', 'x', 'test'), (1, 'coupon_ad', 'x', 'test')",
        "insert into experiment.assignment_errors (experiment_id) values (1)",
        "insert into experiment.removed_products (experiment_id, product_id, removed_at,"
        " created_by) select 1, min(product_id), experiment.clock(), 'test' from catalog.products",
        "insert into experiment.decisions (experiment_id, kind, judgment_text, created_by)"
        " values (1, 'running_judgment', '[예시]', 'test')",
    )
    assert items() == replace(
        empty,
        detail_pages=True,
        other_assets=True,
        assignment_errors=True,
        removed_products=True,
        running_judgments=True,
    )


def test_judgment_reason_depends_on_alerts() -> None:
    quiet = SavedItems(None, False, False, False, False, False, False, False)

    assert _saved_reasons(quiet)["running_judgment"] == "알림이 없어 남긴 판단이 없음"
    alerted = _saved_reasons(replace(quiet, alerts=True))
    assert alerted["running_judgment"] == "알림은 있었지만 남긴 판단이 없음"


def test_views_reason_names_every_gap() -> None:
    def day(number: int, counted: bool, *gaps: tuple[int, int]) -> ExperimentDay:
        start = datetime(2027, 1, number, tzinfo=KST)
        made = [
            Gap(**{"from": start + timedelta(hours=a), "to": start + timedelta(hours=b)}, arm="A")  # type: ignore[arg-type]
            for a, b in gaps
        ]
        return ExperimentDay(start.date(), True, counted, made)

    days = [day(21, True), day(22, True, (20, 24)), day(23, False, (1, 2))]
    assert _views_reason(days, False) == (
        "1월 22일 20:00~24:00, 1월 23일의 행동 기록이 빠져 유입 수가 실제보다 적음"
    )
    assert _views_reason(days[:1], False) is None


def test_draft_is_saved_only_once(session: Session) -> None:
    def save(summary: str | None) -> bool:
        return save_draft(
            session,
            experiment_id=1,
            metrics={"unit": "원"},
            funnel=None,
            ai_recommendation="hold",
            summary=summary,
            ai_reason=None,
            followup_checks=None,
            empty_reasons={"excluded_days": "뺀 날 없음"},
            as_of_at=AFTER_END,
        )

    with session.begin():
        session.connection().exec_driver_sql("set local session_replication_role = replica")
        session.connection().exec_driver_sql("delete from experiment.record_drafts")

    assert save("처음 쓴 글") is True
    assert save("다시 쓴 글") is False
    with session.begin():
        draft = session.get_one(RecordDraft, 1)
        assert (draft.summary, draft.funnel) == ("처음 쓴 글", None)
        assert draft.as_of_at == AFTER_END
