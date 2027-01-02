"""점검을 돌려 저장하기. 시연 DB로 확인하고 모두 되돌린다. 기대값은 daily-check.md 5~7절이다."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from typing import Any

import psycopg
import pytest
from sqlalchemy import Connection, create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from operis.data_access.operis_db.orm import session_on
from operis.data_access.posong.connection import Scenario, set_as_of
from operis.data_access.posong.sales_metrics import SalesMetrics
from operis.worker import daily_check
from operis.worker.daily_check import SavedCheck

KST = timezone(timedelta(hours=9))
LAST_CHECK = datetime(2027, 2, 4, 7, tzinfo=KST)

Run = Callable[[datetime], list[SavedCheck]]


def jan(day: int) -> date:
    """1월의 날짜. 32부터는 2월로 넘어간다."""
    return date(2027, 1, 1) + timedelta(days=day - 1)


def at(day: int, hour: int = 7) -> datetime:
    return datetime(2027, 1, 1, hour, tzinfo=KST) + timedelta(days=day - 1)


@pytest.fixture
def connection(db_url: str, request: pytest.FixtureRequest) -> Iterator[Connection]:
    """쓸 수 있는 연결. 안에서 commit해도 끝나면 모두 되돌린다."""
    name = f"posong_demo_{getattr(request, 'param', 'offset')}"
    engine = create_engine(
        "postgresql+psycopg://",
        creator=lambda: psycopg.connect(db_url, dbname=name),
        poolclass=NullPool,
    )
    with engine.connect() as connection:
        # 먼저 시작해 두지 않으면 세션의 commit이 DB에 정말로 저장된다.
        outer = connection.begin()
        # begin()은 첫 SQL 때 DB에 전해진다. 그 전에 conn.transaction()을 쓰면 정말로 저장된다.
        connection.exec_driver_sql("select 1")
        yield connection
        outer.rollback()


@pytest.fixture
def conn(connection: Connection) -> psycopg.Connection:
    """점검과 같은 트랜잭션을 쓰는 psycopg 연결."""
    driver = connection.connection.driver_connection
    assert isinstance(driver, psycopg.Connection)
    return driver


@pytest.fixture
def run(connection: Connection, conn: psycopg.Connection, monkeypatch: pytest.MonkeyPatch) -> Run:
    """점검이 되돌릴 연결 하나로 읽고 쓰게 한다. 읽을 때는 읽기 전용 계정의 권한만 쓴다."""
    # 점검을 이미 저장해 본 DB에서도 처음부터 점검하게 비운다. 지우기를 막는 트리거를 잠시 끈다.
    conn.execute("set local session_replication_role = replica")
    conn.execute("delete from experiment.daily_check_metrics")
    conn.execute("delete from experiment.daily_checks")
    conn.execute("set local session_replication_role = origin")

    @contextmanager
    def read(_: Scenario, as_of: datetime) -> Iterator[psycopg.Connection]:
        with conn.transaction(force_rollback=True):
            set_as_of(conn, as_of)
            conn.execute("set local role operis_reader")
            yield conn

    def write(_: Scenario, as_of: datetime | None) -> Session:
        return session_on(connection, as_of)

    monkeypatch.setattr(daily_check, "read_posong", read)
    monkeypatch.setattr(daily_check, "operis_session", write)
    return lambda now: list(daily_check.run_daily_checks("offset", now))


def rows(conn: psycopg.Connection, columns: str) -> list[Any]:
    query = f"select {columns} from experiment.daily_checks order by target_date"
    return conn.execute(query).fetchall()  # type: ignore[arg-type]


def change_outside(conn: psycopg.Connection, target: str, changed_at: datetime) -> None:
    product = None if target != "price_error_fix" else 1
    started = None if product is None else changed_at - timedelta(hours=1)
    conn.execute(
        "insert into experiment.decisions (experiment_id, kind, reason, changed_target,"
        " changed_at, created_by, created_at, error_product_id, error_started_at, error_ended_at)"
        " values (1, 'external_change', '[예시]', %s, %s, 'test', %s, %s, %s, %s)",
        [target, changed_at, changed_at, product, started, product and changed_at],
    )


ALL_DAYS = range(21, 35)


@pytest.mark.parametrize(
    ("connection", "signals", "alert_sent", "issues"),
    [
        ("offset", {21, 23, 25, 26, 27, 28, 29, 31, 32, 34}, [27], []),
        ("wobble", {26}, [], []),
        ("gap", None, None, [26]),
        ("growth", None, [], []),
    ],
    indirect=["connection"],
)
def test_documented_days(
    conn: psycopg.Connection,
    run: Run,
    signals: set[int] | None,
    alert_sent: list[int] | None,
    issues: list[int],
) -> None:
    checks = run(LAST_CHECK)

    assert [c.target_date for c in checks] == [jan(d) for d in ALL_DAYS]
    by_status = {d: c.result.status for d, c in zip(ALL_DAYS, checks, strict=True)}
    if signals is not None:
        assert {d for d, s in by_status.items() if s in ("watch", "alert")} == signals
    if alert_sent is not None:
        sent = [d for d, c in zip(ALL_DAYS, checks, strict=True) if c.result.alert_sent]
        assert sent == alert_sent
    assert [d for d, s in by_status.items() if s == "data_issue"] == issues


def test_saves_what_was_judged(conn: psycopg.Connection, run: Run) -> None:
    checks = run(at(28))

    assert rows(conn, "check_id, target_date, run_at, as_of_at, n_a, n_b, excluded_dates")[-1] == (
        *(checks[-1].check_id, jan(27), at(28), at(28), 18_719, 18_781, []),
    )
    assert rows(conn, "status, streak_days, signal_started_on, alert_sent")[-1] == (
        *("alert", 3, jan(25), True),
    )
    saved = conn.execute(
        "select metric, scope, round(diff), round(ci_low), round(ci_high)"
        " from experiment.daily_check_metrics where check_id = %s",
        [checks[-1].check_id],
    ).fetchall()
    assert len(saved) == 6
    # 7시에는 아직 들어오지 않은 환불이 있어 9시의 -2,310원과 다르다(daily-check.md 3절).
    assert next(r for r in saved if r[:2] == ("nonpromo", "cumulative"))[2] == -2306


@pytest.mark.parametrize("connection", ["gap"], indirect=True)
def test_missing_orders_are_an_issue_and_leave_later_sums(
    conn: psycopg.Connection, run: Run
) -> None:
    run(at(28))

    issue, after = rows(conn, "status, issue_reason, overall_decline, excluded_dates")[-2:]
    assert issue == ("data_issue", "1월 26일의 주문 기록이 빠졌습니다.", None, [jan(26)])
    assert after[0] != "data_issue" and after[1:] == (None, False, [jan(26)])


def test_missing_assignments_are_named(conn: psycopg.Connection, run: Run) -> None:
    conn.execute(
        "update experiment.collection_day_coverage set status = 'missing'"
        " where stream = 'assignment' and coverage_date = '2027-01-21'"
    )
    check = run(at(22))[0]

    assert check.result.issue_reason == "1월 21일의 배정 기록이 빠졌습니다."


@pytest.mark.parametrize("connection", ["gap"], indirect=True)
def test_orders_and_assignments_missing_together_are_both_named(
    conn: psycopg.Connection, run: Run
) -> None:
    conn.execute(
        "update experiment.collection_day_coverage set status = 'missing'"
        " where stream = 'assignment' and coverage_date = '2027-01-26'"
    )
    check = run(at(27))[-1]

    assert check.result.issue_reason == "1월 26일의 주문과 배정 기록이 빠졌습니다."


def test_hands_over_saved_checks_before_a_later_day_fails(
    run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    good = daily_check.sales_metrics

    def broken(conn: psycopg.Connection, experiment_id: int, day: date) -> SalesMetrics:
        if day == jan(23):
            raise psycopg.OperationalError
        return good(conn, experiment_id, day)

    monkeypatch.setattr(daily_check, "sales_metrics", broken)
    seen: list[date] = []
    with pytest.raises(ExceptionGroup):
        for check in daily_check.run_daily_checks("offset", at(25)):
            seen.append(check.target_date)

    assert seen == [jan(21), jan(22)]


def test_checks_only_days_past_seven_next_morning(run: Run) -> None:
    assert run(at(22) - timedelta(seconds=1)) == []
    assert [c.target_date for c in run(at(22))] == [jan(21)]
    assert run(at(22, 23)) == []


def test_catching_up_gives_the_same_checks(conn: psycopg.Connection, run: Run) -> None:
    columns = "target_date, as_of_at, status, overall_decline, n_a, n_b, streak_days, alert_sent"
    with conn.transaction(force_rollback=True):
        for day in range(22, 30):
            run(at(day))
        on_time = rows(conn, columns)
    run(at(22))
    run(at(29))

    assert rows(conn, columns) == on_time
    assert rows(conn, "run_at") == [(at(22),), *[(at(29),)] * 7]


def test_failed_save_leaves_nothing_and_stops_there(conn: psycopg.Connection, run: Run) -> None:
    run(at(22))
    conn.execute(
        "alter table experiment.daily_check_metrics add constraint broken check (false) not valid"
    )
    with pytest.raises(ExceptionGroup, match="끝내지 못했습니다"):
        run(at(25))
    assert rows(conn, "target_date") == [(jan(21),)]

    conn.execute("alter table experiment.daily_check_metrics drop constraint broken")
    run(at(25))
    assert rows(conn, "target_date") == [(jan(d),) for d in range(21, 25)]


@pytest.mark.parametrize("target", ["banner", "landing_page", "discount"])
def test_stops_from_the_day_conditions_changed(
    conn: psycopg.Connection, run: Run, target: str
) -> None:
    change_outside(conn, target, at(25, 15))
    change_outside(conn, target, at(24, 0))

    assert [c.target_date for c in run(at(28))] == [jan(d) for d in (21, 22, 23)]


def test_price_fix_does_not_stop_checks(conn: psycopg.Connection, run: Run) -> None:
    change_outside(conn, "price_error_fix", at(23, 15))

    assert run(at(28))[-1].target_date == jan(27)


@pytest.mark.parametrize("connection", ["pre"], indirect=True)
def test_nothing_to_check_before_approval(run: Run) -> None:
    assert run(LAST_CHECK) == []
