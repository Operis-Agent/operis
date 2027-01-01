"""alembic 명령이 실행하는 파일. 변경을 상황별 DB마다 차례로 적용한다."""

import os
from typing import get_args

import psycopg
from alembic import context
from sqlalchemy import Connection, create_engine
from sqlalchemy.pool import NullPool

from operis.data_access.posong.connection import Scenario


def run(connection: Connection) -> None:
    context.configure(connection=connection, version_table_schema="experiment")
    with context.begin_transaction():
        context.run_migrations()


def run_all() -> None:
    url = os.environ["APP_DB_URL"]
    names = [f"posong_demo_{scenario}" for scenario in get_args(Scenario)]
    with psycopg.connect(url, dbname="postgres", connect_timeout=5) as conn:
        found = {name for (name,) in conn.execute("select datname from pg_database")}
    if found.isdisjoint(names):
        raise RuntimeError("상황별 DB가 하나도 없습니다. 덤프를 먼저 넣으세요.")

    for name in names:
        if name not in found:
            print(f"{name}: DB가 없어 건너뜀")
            continue
        print(name)
        engine = create_engine(
            "postgresql+psycopg://",
            creator=lambda name=name: psycopg.connect(url, dbname=name, connect_timeout=5),
            poolclass=NullPool,
        )
        with engine.connect() as connection:
            run(connection)


# 테스트는 끝나면 되돌릴 연결을 직접 넘긴다.
given = context.config.attributes.get("connection")
if given is None:
    run_all()
else:
    run(given)
