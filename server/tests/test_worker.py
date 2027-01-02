"""worker가 상황별 DB의 queue를 처리하는지 본다. 시연 DB 대신 빈 DB 다섯 개를 만들어 쓴다."""

import asyncio
import logging
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import get_args

import psycopg
import pytest
from procrastinate import App
from psycopg import sql

from operis.data_access.operis_db import queue
from operis.data_access.operis_db.queue import QueueName, queue_app
from operis.data_access.posong.connection import Scenario
from operis.worker import run

SCENARIOS: tuple[Scenario, ...] = get_args(Scenario)
_DB_NAME = "operis_test_queue_{}"
_QUEUE_SQL = Path(queue.__file__).with_name("migrations") / "versions" / "0003_queue.sql"

FAILING = "CUS-000001은 왜 안 샀어?"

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
