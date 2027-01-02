"""worker 하나가 상황별 DB 다섯 개에서 자기 queue의 작업을 꺼내 실행한다."""

import asyncio
import json
import logging
import os
import signal
import sys
from typing import get_args

from procrastinate import App, JobContext
from pydantic import JsonValue

from operis.contracts.investigation_request import InvestigationRequest
from operis.data_access.operis_db.investigation_jobs import INVESTIGATION_TASK, queued_at
from operis.data_access.operis_db.orm import operis_session
from operis.data_access.operis_db.queue import QueueName, queue_app
from operis.data_access.operis_db.retention import purge_expired
from operis.data_access.posong.connection import Scenario
from operis.worker.daily_check import check_and_enqueue
from operis.worker.investigation import refuse_real_ai, run_investigation

logger = logging.getLogger(__name__)

# DB마다 동시에 처리할 작업의 수. AI worker는 조사하는 동안 온 질문도 처리해야 한다.
CONCURRENCY: dict[QueueName, int] = {"check": 1, "ai": 2}


def add_tasks(app: App, scenario: Scenario) -> None:
    """worker가 실행할 작업을 더한다. 결과는 작업을 꺼낸 scenario의 DB에 저장한다."""

    # timestamp는 라이브러리가 넣는 예정 시각이다. 점검할 날은 기준 시각으로 정하므로 쓰지 않는다.
    @app.task(name="daily_check", queue="check", queueing_lock="daily_check")
    def daily_check(timestamp: int) -> None:
        try:
            try:
                for check in check_and_enqueue(scenario):
                    logger.info("%s %s %s", scenario, check.target_date, check.result.status)
            finally:
                # 점검이 실패해도 보관 기간이 지난 기록은 지운다.
                with operis_session(scenario) as session:
                    logger.info("%s 지난 고객별 기록 %d건을 지움", scenario, purge_expired(session))
        except Exception:
            # 라이브러리가 남기는 오류에는 어느 DB인지가 없다.
            logger.error("%s의 매일 점검을 끝내지 못함", scenario)
            raise

    @app.task(name=INVESTIGATION_TASK, queue="ai", pass_context=True)
    def investigation(context: JobContext, **values: JsonValue) -> None:
        job_id = context.job.id
        assert job_id is not None
        request = InvestigationRequest.model_validate_json(json.dumps(values))
        with operis_session(scenario) as session:
            investigation_id = run_investigation(
                session, scenario, request, job_id=job_id, queued_at=queued_at(session, job_id)
            )
        # 마케터가 부탁한 말은 남기지 않는다.
        logger.info("%s %s의 조사 %s번을 마침", scenario, request.target_date, investigation_id)

    if _daily_check_enabled():
        # 한국 시간 오전 7시. 두 worker가 모두 넣으려 해도 DB가 같은 시각의 작업을 하나만 받는다.
        app.periodic(cron="0 22 * * *")(daily_check)


def _daily_check_enabled() -> bool:
    value = os.environ.get("DAILY_CHECK_ENABLED", "false")
    if value not in ("true", "false"):
        raise ValueError(f"DAILY_CHECK_ENABLED는 true나 false로 적습니다: {value}")
    return value == "true"


async def run_worker(queue: QueueName) -> None:
    """취소할 때까지 돈다. 취소하면 하던 작업을 마치고 끝난다.

    DB 하나라도 지켜볼 수 없으면 모두 멈추고 오류를 낸다. 다시 켜는 것은 실행 환경이 맡는다.
    """
    async with asyncio.TaskGroup() as group:
        for scenario in get_args(Scenario):
            group.create_task(_watch(queue, scenario))


async def _watch(queue: QueueName, scenario: Scenario) -> None:
    app = queue_app(scenario)
    add_tasks(app, scenario)
    async with app.open_async():
        logger.info("posong_demo_%s의 %s queue를 지켜본다", scenario, queue)
        await app.run_worker_async(
            queues=[queue],
            name=f"{queue}-{scenario}",
            concurrency=CONCURRENCY[queue],
            # 다섯 개가 저마다 받으면 마지막 것만 멈추므로 main에서 한 번만 받는다.
            install_signal_handlers=False,
        )
    # 라이브러리는 DB가 끊겨도 오류 없이 끝난다.
    raise RuntimeError(f"posong_demo_{scenario}의 {queue} queue를 더 지켜볼 수 없습니다.")


def set_up_logging() -> None:
    """라이브러리가 작업에 넣은 값(마케터의 질문 등)을 로그에 적지 않게 한다."""
    handler = logging.StreamHandler()
    handler.addFilter(_hide_job_values)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
        handlers=[handler],
    )
    # 작업을 시작하고 끝낼 때마다 INFO로 넣은 값과 결과를 모두 적는다.
    logging.getLogger("procrastinate").setLevel(logging.WARNING)


def _hide_job_values(record: logging.LogRecord) -> bool:
    # 실패한 작업은 남기되 이름과 번호만 적는다. job은 라이브러리가 로그에 붙인 값이다.
    if record.name.startswith("procrastinate") and (job := getattr(record, "job", None)):
        record.msg = f"작업 {job['task_name']}[{job['id']}]: {getattr(record, 'action', '')}"
        record.args = None
    return True


def main(queue: QueueName) -> None:
    if queue == "ai":
        # 켠 뒤에 거절하면 기다리던 조사가 모두 실패로 끝난다.
        refuse_real_ai()

    async def run() -> None:
        task = asyncio.current_task()
        assert task is not None
        if sys.platform != "win32":
            asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, task.cancel)
        await run_worker(queue)

    try:
        # psycopg는 Windows의 기본 이벤트 루프에서 돌지 않는다.
        asyncio.run(run(), loop_factory=asyncio.SelectorEventLoop)
    except (KeyboardInterrupt, asyncio.CancelledError):
        logger.info("%s worker를 멈췄다", queue)
