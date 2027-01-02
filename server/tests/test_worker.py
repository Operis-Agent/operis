"""worker가 상황별 DB의 queue를 처리하는지 본다. 시연 DB 대신 빈 DB 다섯 개를 만들어 쓴다."""

import asyncio
import logging
import os
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import get_args

import psycopg
import pytest
from procrastinate import App
from procrastinate.periodic import PeriodicDeferrer
from psycopg import sql
from sqlalchemy import text
from sqlalchemy.orm import Session

from operis.data_access.operis_db import queue
from operis.data_access.operis_db.queue import QueueName, queue_app
from operis.data_access.operis_db.retention import purge_expired
from operis.data_access.posong.connection import Scenario
from operis.rules.daily_check import CheckResult
from operis.worker import run
from operis.worker.daily_check import SavedCheck

SCENARIOS: tuple[Scenario, ...] = get_args(Scenario)
_DB_NAME = "operis_test_queue_{}"
_QUEUE_SQL = Path(queue.__file__).with_name("migrations") / "versions" / "0003_queue.sql"

FAILING = "CUS-000001은 왜 안 샀어?"

SEVEN_IN_KOREA = datetime(2027, 1, 27, 22, tzinfo=UTC)  # 1월 28일 오전 7시

add_real_tasks = run.add_tasks  # fixture가 가짜 작업으로 바꾸기 전의 것

Log = list[tuple[str, Scenario, str]]


@pytest.fixture
def log(db_url: str, monkeypatch: pytest.MonkeyPatch) -> Iterator[Log]:
    """빈 queue 다섯 개를 만들고, 가짜 작업이 시작하고 끝난 순서를 돌려준다."""
    monkeypatch.setenv("APP_DB_URL", db_url)
    monkeypatch.setattr(queue, "_DB_NAME", _DB_NAME)
    log: Log = []

    def add_tasks(app: App, scenario: Scenario) -> None:
        @app.task(name="work")
        async def work(label: str) -> None:
            log.append(("start", scenario, label))
            await asyncio.sleep(0.3)
            if label == FAILING:
                raise RuntimeError("가짜 작업이 실패함")
            log.append(("end", scenario, label))

    monkeypatch.setattr(run, "add_tasks", add_tasks)
    names = [sql.Identifier(_DB_NAME.format(scenario)) for scenario in SCENARIOS]
    drop = sql.SQL("drop database if exists {} with (force)")
    with psycopg.connect(db_url, dbname="postgres", autocommit=True) as server:
        try:
            for scenario, name in zip(SCENARIOS, names, strict=True):
                server.execute(drop.format(name))
                server.execute(sql.SQL("create database {} template template0").format(name))
                with psycopg.connect(db_url, dbname=_DB_NAME.format(scenario)) as conn:
                    conn.execute("create schema experiment")
                    conn.execute("set local search_path to experiment")
                    conn.execute(_QUEUE_SQL.read_bytes())
            yield log
        finally:
            for name in names:
                server.execute(drop.format(name))


def put(scenario: Scenario, to: QueueName, *labels: str, lock: str | None = None) -> None:
    with queue_app(scenario).open() as app:
        for label in labels:
            app.configure_task("work", queue=to, lock=lock).defer(label=label)


def statuses(scenario: Scenario) -> list[tuple[str, str]]:
    with queue_app(scenario).open() as app:
        jobs = sorted(app.job_manager.list_jobs(), key=lambda job: job.id or 0)
        return [(str(job.task_kwargs["label"]), job.status or "") for job in jobs]


def work_until(name: QueueName, done: Callable[[], bool]) -> None:
    """done이 될 때까지 worker를 돌리고 멈춘다."""

    async def main() -> None:
        worker = asyncio.create_task(run.run_worker(name))
        async with asyncio.timeout(20):
            while not done() and not worker.done():
                await asyncio.sleep(0.05)
        worker.cancel()
        await worker

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(main(), loop_factory=asyncio.SelectorEventLoop)


def test_one_worker_handles_every_database(log: Log) -> None:
    for scenario in SCENARIOS:
        put(scenario, "ai", f"{scenario}의 질문")
    # 끝나기 전에 멈춰도 하던 작업은 마친다.
    work_until("ai", lambda: len(log) >= len(SCENARIOS))
    assert sorted(log) == sorted(
        (step, scenario, f"{scenario}의 질문")
        for scenario in SCENARIOS
        for step in ("start", "end")
    )
    for scenario in SCENARIOS:
        assert statuses(scenario) == [(f"{scenario}의 질문", "succeeded")]


def test_same_experiment_runs_in_order_and_others_run_together(log: Log) -> None:
    put("offset", "ai", "첫째", "둘째", "셋째", lock="investigation:1")
    put("offset", "ai", "다른 실험", lock="investigation:2")
    work_until("ai", lambda: len(log) == 8)
    same = [(step, label) for step, _, label in log if label != "다른 실험"]
    assert same == [(step, n) for n in ("첫째", "둘째", "셋째") for step in ("start", "end")]
    # 둘째보다 나중에 넣었지만, 첫째가 도는 동안 함께 돈다.
    assert log.index(("start", "offset", "다른 실험")) < log.index(("end", "offset", "첫째"))


def test_check_queue_runs_without_ai_worker(log: Log) -> None:
    put("offset", "ai", "조사")
    put("offset", "check", "점검")
    work_until("check", lambda: len(log) == 2)
    assert statuses("offset") == [("조사", "todo"), ("점검", "succeeded")]


def test_job_values_are_not_logged(
    log: Log, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root, library = logging.getLogger(), logging.getLogger("procrastinate")
    monkeypatch.setattr(root, "handlers", [])
    monkeypatch.setattr(root, "level", root.level)
    monkeypatch.setattr(library, "level", library.level)
    run.set_up_logging()
    put("offset", "ai", "그냥 질문", FAILING)
    work_until("ai", lambda: len(log) == 3)
    assert statuses("offset") == [("그냥 질문", "succeeded"), (FAILING, "failed")]
    written = capsys.readouterr().err
    assert "작업 work[2]: job_error" in written
    assert "가짜 작업이 실패함" in written
    assert "질문" not in written and "CUS-" not in written


def test_worker_fails_when_a_database_is_gone(log: Log, db_url: str) -> None:
    async def main() -> None:
        worker = asyncio.create_task(run.run_worker("ai"))
        await asyncio.sleep(1)
        assert not worker.done()
        async with await psycopg.AsyncConnection.connect(
            db_url, dbname="postgres", autocommit=True
        ) as server:
            await server.execute("drop database operis_test_queue_gap with (force)")
        await asyncio.wait_for(worker, 60)

    with pytest.raises(ExceptionGroup):
        asyncio.run(main(), loop_factory=asyncio.SelectorEventLoop)


def scheduled(at: datetime) -> list[datetime]:
    """그 시각에 켠 worker가 넣을 정기 작업의 예정 시각."""
    app = queue_app("offset")
    add_real_tasks(app, "offset")
    jobs = PeriodicDeferrer(app.periodic_registry).get_previous_tasks(at.timestamp())
    return [datetime.fromtimestamp(timestamp, UTC) for _, timestamp in jobs]


def test_daily_check_is_scheduled_at_seven_only_when_enabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("APP_DB_URL", "postgresql://")
    after, before = SEVEN_IN_KOREA + timedelta(minutes=1), SEVEN_IN_KOREA - timedelta(minutes=1)

    monkeypatch.delenv("DAILY_CHECK_ENABLED", raising=False)
    assert scheduled(after) == []
    monkeypatch.setenv("DAILY_CHECK_ENABLED", "false")
    assert scheduled(after) == []
    monkeypatch.setenv("DAILY_CHECK_ENABLED", "true")
    assert (scheduled(before), scheduled(after)) == ([], [SEVEN_IN_KOREA])
    monkeypatch.setenv("DAILY_CHECK_ENABLED", "True")
    with pytest.raises(ValueError, match="true나 false"):
        scheduled(after)


def test_restarted_worker_does_not_add_the_same_day_twice(
    log: Log, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DAILY_CHECK_ENABLED", "true")

    async def start(at: datetime) -> None:
        app = queue_app("offset")
        add_real_tasks(app, "offset")
        async with app.open_async():
            deferrer = PeriodicDeferrer(app.periodic_registry)
            await deferrer.defer_jobs(deferrer.get_previous_tasks(at.timestamp()))

    def finish_jobs() -> None:
        # 기다리는 작업이 있으면 다음 것을 넣지 않으므로, 끝난 뒤에 다시 켠 경우를 본다.
        with psycopg.connect(url, dbname=_DB_NAME.format("offset")) as conn:
            conn.execute("set local search_path to experiment")
            conn.execute("update procrastinate_jobs set status = 'succeeded'")

    url = os.environ["APP_DB_URL"]
    for minutes, count in [(0, 1), (5, 1), (24 * 60, 2)]:
        at = SEVEN_IN_KOREA + timedelta(minutes=minutes, seconds=1)
        asyncio.run(start(at), loop_factory=asyncio.SelectorEventLoop)
        with queue_app("offset").open() as app:
            jobs = list(app.job_manager.list_jobs())
        assert [(job.task_name, job.queue) for job in jobs] == [("daily_check", "check")] * count
        finish_jobs()


def test_daily_check_runs_for_its_own_database_and_always_purges(
    log: Log, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def check(scenario: Scenario) -> Iterator[SavedCheck]:
        log.append(("check", scenario, ""))
        result = CheckResult("no_signal", False, None, 0, None, False)
        yield SavedCheck(1, 1, date(2027, 1, 27), result)
        if scenario == "gap":
            raise RuntimeError("가짜 점검이 실패함")
        log.append(("checked", scenario, ""))

    @contextmanager
    def session(scenario: Scenario) -> Iterator[Scenario]:
        yield scenario

    def purge(scenario: Scenario) -> int:
        log.append(("purge", scenario, ""))
        return 0

    monkeypatch.setattr(run, "add_tasks", add_real_tasks)
    monkeypatch.setattr(run, "check_and_enqueue", check)
    monkeypatch.setattr(run, "operis_session", session)
    monkeypatch.setattr(run, "purge_expired", purge)
    for scenario in SCENARIOS:
        with queue_app(scenario).open() as app:
            app.configure_task("daily_check", queue="check").defer(timestamp=0)
    work_until("check", lambda: [step for step, *_ in log].count("purge") == len(SCENARIOS))

    for scenario in SCENARIOS:
        failed = scenario == "gap"
        steps = ["check", "purge"] if failed else ["check", "checked", "purge"]
        assert [step for step, where, _ in log if where == scenario] == steps
        with queue_app(scenario).open() as app:
            (job,) = app.job_manager.list_jobs()
        assert job.status == ("failed" if failed else "succeeded")
    assert "가짜 점검이 실패함" in caplog.text
    assert "gap의 매일 점검을 끝내지 못함" in caplog.text


def customer_rows(session: Session) -> int:
    counts = [
        f"(select count(*) from experiment.{table})"
        for table in ("customer_events", "assignments", "assignment_errors")
    ]
    with session.begin():
        return session.scalars(text("select " + " + ".join(counts))).one()


def set_clock(session: Session, as_of: str | None) -> None:
    with session.begin():
        session.execute(text("delete from experiment.demo_clock"))
        if as_of is not None:
            session.execute(
                text("insert into experiment.demo_clock values (true, now(), :as_of)"),
                {"as_of": as_of},
            )


def test_purge_counts_three_months_by_the_demo_clock(session: Session) -> None:
    before = customer_rows(session)
    assert before > 0

    set_clock(session, "2027-02-04 09:00+09")
    assert purge_expired(session) == 0
    assert customer_rows(session) == before

    set_clock(session, "2027-06-01 09:00+09")
    assert purge_expired(session) > 0
    assert customer_rows(session) < before


def test_purge_stops_without_a_clock(session: Session) -> None:
    set_clock(session, None)
    with pytest.raises(RuntimeError, match="기준 시각이 없어"):
        purge_expired(session)
