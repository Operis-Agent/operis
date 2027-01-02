"""점검 뒤에 조사를 AI queue에 넣기. queue는 빈 DB를 만들어 쓰고, 점검은 시연 DB에서 되돌린다."""

import json
from collections.abc import Callable, Iterator
from datetime import date, datetime
from pathlib import Path
from typing import Any

import psycopg
import pytest
from procrastinate import App
from psycopg import sql
from test_daily_check import at, conn, connection, jan, rows, run

from operis.contracts.investigation_request import InvestigationRequest
from operis.contracts.investigation_request_fakes import REQUEST_BY_CHECK, REQUEST_BY_MARKETER
from operis.data_access.operis_db import queue
from operis.data_access.operis_db.investigation_jobs import enqueue_investigation
from operis.data_access.operis_db.queue import queue_app
from operis.rules.daily_check import needs_investigation
from operis.worker import daily_check

__all__ = ["conn", "connection", "run"]  # 점검 테스트의 fixture를 함께 쓴다.

_DB_NAME = "operis_test_enqueue"
_QUEUE_SQL = Path(queue.__file__).with_name("migrations") / "versions" / "0003_queue.sql"

Check = Callable[[datetime], list[date]]


@pytest.fixture
def app(db_url: str, monkeypatch: pytest.MonkeyPatch) -> Iterator[App]:
    monkeypatch.setenv("APP_DB_URL", db_url)
    monkeypatch.setattr(queue, "_DB_NAME", _DB_NAME)
    name = sql.Identifier(_DB_NAME)
    drop = sql.SQL("drop database if exists {} with (force)").format(name)
    with psycopg.connect(db_url, dbname="postgres", autocommit=True) as server:
        server.execute(drop)
        try:
            server.execute(sql.SQL("create database {} template template0").format(name))
            with psycopg.connect(db_url, dbname=_DB_NAME) as made:
                made.execute("create schema experiment")
                made.execute("set local search_path to experiment")
                made.execute(_QUEUE_SQL.read_bytes())
            with queue_app("offset").open() as opened:
                yield opened
        finally:
            server.execute(drop)


@pytest.fixture
def check(run: object, app: App) -> Check:
    """점검하고 조사를 넣는다. run은 점검이 되돌릴 연결을 쓰게 바꿔 둔다."""
    return lambda now: [c.target_date for c in daily_check.check_and_enqueue("offset", now)]


def jobs(app: App) -> list[Any]:
    return sorted(app.job_manager.list_jobs(), key=lambda job: job.id or 0)


def queued_days(app: App) -> list[str]:
    return [str(job.task_kwargs["target_date"]) for job in jobs(app)]


def set_status(db_url: str, job_id: int, status: str) -> None:
    with psycopg.connect(db_url, dbname=_DB_NAME) as made:
        made.execute("set local search_path to experiment")
        made.execute("update procrastinate_jobs set status = %s where id = %s", [status, job_id])


def test_job_carries_the_request_and_keeps_the_order_of_one_experiment(app: App) -> None:
    job_id = enqueue_investigation(app, REQUEST_BY_MARKETER)
    (job,) = jobs(app)

    assert (job.id, job.queue, job.task_name) == (job_id, "ai", "investigation")
    assert (job.lock, job.queueing_lock) == ("investigation:1", "investigation:1:2027-01-27")
    assert InvestigationRequest.model_validate_json(json.dumps(job.task_kwargs)) == (
        REQUEST_BY_MARKETER
    )


@pytest.mark.parametrize(
    ("status", "is_added"),
    [("todo", False), ("doing", False), ("succeeded", True), ("failed", True)],
)
def test_same_day_is_not_added_while_waiting_or_running(
    db_url: str, app: App, status: str, is_added: bool
) -> None:
    first = enqueue_investigation(app, REQUEST_BY_CHECK)
    assert first is not None
    set_status(db_url, first, status)

    assert (enqueue_investigation(app, REQUEST_BY_CHECK) is not None) == is_added


def test_other_days_and_experiments_are_added(app: App) -> None:
    others = [{"target_date": jan(28)}, {"experiment_id": 2}]
    requests = [REQUEST_BY_CHECK, *(REQUEST_BY_CHECK.model_copy(update=o) for o in others)]

    assert None not in [enqueue_investigation(app, request) for request in requests]


def test_losing_a_race_is_not_an_error(app: App, monkeypatch: pytest.MonkeyPatch) -> None:
    enqueue_investigation(app, REQUEST_BY_CHECK)
    monkeypatch.setattr(app.job_manager, "list_jobs", lambda **_: [])

    assert enqueue_investigation(app, REQUEST_BY_CHECK) is None


def test_only_watch_and_alert_are_investigated() -> None:
    statuses = ["no_signal", "watch", "alert", "data_issue"]
    assert [s for s in statuses if needs_investigation(s)] == ["watch", "alert"]


def test_signal_days_are_queued_in_order(check: Check, app: App) -> None:
    assert check(at(28)) == [jan(d) for d in range(21, 28)]
    assert queued_days(app) == [f"2027-01-{d}" for d in (21, 23, 25, 26, 27)]

    assert check(at(28)) == []
    assert len(jobs(app)) == 5


def test_lost_investigation_is_queued_first_next_time(
    conn: psycopg.Connection, check: Check, app: App, monkeypatch: pytest.MonkeyPatch
) -> None:
    good = daily_check.enqueue_investigation

    def broken(app: App, request: InvestigationRequest) -> int | None:
        if request.target_date == jan(23):
            raise ConnectionError
        return good(app, request)

    monkeypatch.setattr(daily_check, "enqueue_investigation", broken)
    with pytest.raises(ExceptionGroup):
        check(at(28))
    # 점검은 남고, 조사를 넣지 못한 날 뒤로는 점검하지 않는다.
    assert rows(conn, "target_date") == [(jan(d),) for d in (21, 22, 23)]

    monkeypatch.setattr(daily_check, "enqueue_investigation", good)
    check(at(28))
    assert queued_days(app) == [f"2027-01-{d}" for d in (21, 23, 25, 26, 27)]


def test_broken_queue_does_not_hold_back_new_alerts(
    conn: psycopg.Connection, check: Check, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(app: App, request: InvestigationRequest) -> int | None:
        raise ConnectionError

    monkeypatch.setattr(daily_check, "enqueue_investigation", broken)
    for day in range(22, 29):
        try:
            check(at(day))
        except ExceptionGroup as group:
            assert all(isinstance(e, ConnectionError) for e in group.exceptions)

    assert rows(conn, "target_date, alert_sent")[-1] == (jan(27), True)


def test_started_investigation_is_not_queued_again(
    db_url: str, conn: psycopg.Connection, check: Check, app: App
) -> None:
    check(at(22))
    (job,) = jobs(app)
    set_status(db_url, job.id, "failed")
    with conn.transaction(force_rollback=True):
        conn.execute(
            "insert into experiment.investigations (kind, experiment_id, check_id, started_at,"
            " finished_at, stop_reason) select 'investigation', 1, check_id, %s, %s, 'failed'"
            " from experiment.daily_checks",
            [at(22), at(22)],
        )
        check(at(22))
        assert len(jobs(app)) == 1

    # 조사 줄을 남기지 못하고 작업만 실패했으면 다시 넣는다.
    check(at(22))
    assert [j.status for j in jobs(app)] == ["failed", "todo"]


def test_later_saved_checks_are_not_queued_at_an_earlier_clock(
    run: Callable[[datetime], object], check: Check, app: App
) -> None:
    run(at(28))  # 점검만 미리 저장함

    check(at(24))

    assert queued_days(app) == ["2027-01-23"]


@pytest.mark.parametrize(
    ("options", "queued"), [([], ["2027-01-21"]), (["--checks-only"], [])], ids=["기본", "점검만"]
)
def test_command_queues_unless_told_checks_only(
    conn: psycopg.Connection,
    check: Check,
    app: App,
    monkeypatch: pytest.MonkeyPatch,
    options: list[str],
    queued: list[str],
) -> None:
    conn.execute("delete from experiment.demo_clock")
    conn.execute("insert into experiment.demo_clock values (true, now(), %s)", [at(22)])
    monkeypatch.setattr("sys.argv", ["daily_check", "offset", *options])
    daily_check.main()

    assert rows(conn, "target_date") == [(jan(21),)]
    assert queued_days(app) == queued
