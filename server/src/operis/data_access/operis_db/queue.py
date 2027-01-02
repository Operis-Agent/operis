"""상황별 DB 안의 queue에 연결한다. 점검용과 AI용은 queue 이름으로 나눈다."""

import os
from typing import Literal, get_args

from procrastinate import App, PsycopgConnector
from psycopg.conninfo import make_conninfo

from operis.data_access.posong.connection import Scenario

QueueName = Literal["check", "ai"]

_DB_NAME = "posong_demo_{}"


def queue_app(scenario: Scenario) -> App:
    """그 상황의 DB에 작업을 넣거나 꺼내는 App. 쓰기 전에 open()이나 open_async()로 연다."""
    if scenario not in get_args(Scenario):
        raise ValueError(f"없는 시연 상황입니다: {scenario}")
    conninfo = make_conninfo(
        os.environ["APP_DB_URL"],
        dbname=_DB_NAME.format(scenario),
        connect_timeout=5,
        # queue의 테이블도 experiment 스키마에 있고, 라이브러리는 스키마 없이 이름만 쓴다.
        options="-c search_path=experiment",
    )
    # worker 하나가 DB 다섯 개에 연결하므로 DB마다 여는 연결을 적게 둔다.
    # DB가 사라지면 timeout초 뒤에 오류가 난다.
    return App(connector=PsycopgConnector(conninfo=conninfo, min_size=1, max_size=4, timeout=10))
