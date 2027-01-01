"""worker 하나가 상황별 DB 다섯 개에서 자기 queue의 작업을 꺼내 실행한다."""

import asyncio
import logging
import signal
import sys
from typing import get_args

from procrastinate import App

from operis.data_access.operis_db.queue import QueueName, queue_app
from operis.data_access.posong.connection import Scenario

logger = logging.getLogger(__name__)

# DB마다 동시에 처리할 작업의 수. AI worker는 조사하는 동안 온 질문도 처리해야 한다.
CONCURRENCY: dict[QueueName, int] = {"check": 1, "ai": 2}


def add_tasks(app: App, scenario: Scenario) -> None:
    """worker가 실행할 작업을 더한다. 결과는 작업을 꺼낸 scenario의 DB에 저장한다.

    아직 점검과 조사가 없어 비어 있다. 만들면 여기에 더한다.
    """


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


def main(queue: QueueName) -> None:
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
