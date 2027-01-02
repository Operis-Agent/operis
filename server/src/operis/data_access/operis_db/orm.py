"""Operis DB에 저장하는 SQLAlchemy의 공통 부분. 테이블의 클래스는 저장하는 코드 옆에 둔다.

회사 DB는 여기서 읽지 않는다. posong/connection.py의 읽기 전용 연결로 읽는다.
"""

import os
from datetime import datetime
from functools import lru_cache
from typing import Any, get_args

from sqlalchemy import (
    BigInteger,
    Connection,
    DateTime,
    Dialect,
    Engine,
    MetaData,
    Text,
    TypeDecorator,
    create_engine,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import make_url
from sqlalchemy.event import listen
from sqlalchemy.orm import DeclarativeBase, Session, SessionTransaction

from operis.data_access.posong.connection import Scenario


def storable(value: Any) -> Any:
    """DB가 받지 않는 글자(NUL, 짝이 없는 surrogate)를 바꿔 저장이 실패하지 않게 한다."""
    match value:
        case str():
            return value.replace("\0", "").encode(errors="replace").decode()
        case list():
            return [storable(each) for each in value]
        case dict():
            return {storable(key): storable(each) for key, each in value.items()}
        case _:
            return value


class CleanText(TypeDecorator[str]):
    impl = Text
    cache_ok = True

    def process_bind_param(self, value: Any, dialect: Dialect) -> Any:
        return storable(value)


class CleanJson(TypeDecorator[Any]):
    # 파이썬의 None은 JSON의 null이 아니라 빈 칸으로 저장한다.
    impl = JSONB(none_as_null=True)
    cache_ok = True

    def process_bind_param(self, value: Any, dialect: Dialect) -> Any:
        return storable(value)


class Base(DeclarativeBase):
    """테이블의 구조는 Alembic 변경 파일이 정한다. 여기서 테이블을 만들지 않는다."""

    metadata = MetaData(schema="experiment")
    type_annotation_map = {
        int: BigInteger,
        str: CleanText,
        datetime: DateTime(timezone=True),
        dict[str, Any]: CleanJson,
        list[Any]: CleanJson,
    }


def operis_session(scenario: Scenario, as_of: datetime | None = None) -> Session:
    """저장할 세션. `with operis_session("offset") as session, session.begin():`으로 쓴다.

    as_of는 experiment.clock()이 줄 시각이다. 없으면 DB의 시연 시계를 쓴다.
    """
    if scenario not in get_args(Scenario):
        raise ValueError(f"없는 시연 상황입니다: {scenario}")
    if as_of is not None and as_of.tzinfo is None:
        raise ValueError("기준 시각에 시간대가 없습니다.")
    return session_on(_engine(os.environ["APP_DB_URL"], scenario), as_of)


def session_on(bind: Engine | Connection, as_of: datetime | None = None) -> Session:
    """테스트는 트랜잭션을 시작해 둔 연결을 넘긴다. 세션이 commit해도 그 연결에서 되돌릴 수 있다."""
    # 트랜잭션은 부르는 쪽이 begin()으로 나눈다. begin() 없이 쓰면 오류다.
    session = Session(bind, autobegin=False, join_transaction_mode="create_savepoint")

    def set_clock(_: Session, __: SessionTransaction, connection: Connection) -> None:
        now = connection.scalar(
            text("select coalesce(cast(:as_of as timestamptz), experiment.demo_as_of())::text"),
            {"as_of": as_of},
        )
        # 비워 두면 experiment.clock()이 실제 시각을 준다.
        if now is None:
            raise RuntimeError("기준 시각이 없어 Operis DB에 저장할 수 없습니다.")
        connection.execute(text("select set_config('posong.as_of', :now, true)"), {"now": now})

    # 설정은 트랜잭션마다 사라지므로 시작할 때마다 넣는다.
    listen(session, "after_begin", set_clock)
    return session


@lru_cache
def _engine(url: str, scenario: Scenario) -> Engine:
    return create_engine(
        make_url(url).set(drivername="postgresql+psycopg", database=f"posong_demo_{scenario}"),
        connect_args={"connect_timeout": 5},
        pool_pre_ping=True,
        # 저장에 실패한 오류에 질문이나 답의 글이 섞이지 않게 한다.
        hide_parameters=True,
    )
