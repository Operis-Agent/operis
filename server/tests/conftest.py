import os
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime

import psycopg
import pytest
from psycopg.conninfo import make_conninfo
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from operis.data_access.operis_db.orm import session_on
from operis.data_access.posong.connection import Scenario, set_as_of
from operis.data_access.tools import _run


@pytest.fixture
def db_url(monkeypatch: pytest.MonkeyPatch) -> str:
    """시연 DB의 주소. 없으면 건너뛴다. read_posong도 이 DB를 읽는다."""
    url = os.environ.get("TEST_DB_URL")
    if url is None:
        pytest.skip("TEST_DB_URL이 없어 시연 DB로 확인하지 못함")
    monkeypatch.setenv("AI_DB_URL", url)
    return url


@pytest.fixture
def conn(db_url: str, request: pytest.FixtureRequest) -> Iterator[psycopg.Connection]:
    """쓸 수 있는 연결. 끝나면 모두 되돌린다. 상황을 정하지 않으면 offset이다."""
    with psycopg.connect(
        db_url, dbname=f"posong_demo_{getattr(request, 'param', 'offset')}"
    ) as conn:
        with conn.transaction(force_rollback=True):
            yield conn


@pytest.fixture
def session(db_url: str) -> Iterator[Session]:
    """Operis DB에 저장하는 세션. 안에서 commit해도 끝나면 모두 되돌린다."""
    engine = create_engine(
        "postgresql+psycopg://",
        creator=lambda: psycopg.connect(db_url, dbname="posong_demo_offset"),
        poolclass=NullPool,
    )
    with engine.connect() as connection:
        # 먼저 시작해 두지 않으면 세션의 commit이 DB에 정말로 저장된다.
        outer = connection.begin()
        with session_on(connection) as session:
            yield session
        outer.rollback()


@pytest.fixture
def reader(db_url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """도구가 읽기 전용 계정으로 시연 DB를 읽게 한다."""
    monkeypatch.setenv("AI_DB_URL", make_conninfo(db_url, options="-c role=operis_reader"))


@pytest.fixture
def changed(conn: psycopg.Connection, monkeypatch: pytest.MonkeyPatch) -> psycopg.Connection:
    """도구가 이 연결로 읽게 한다. 여기서 바꾼 것은 끝나면 되돌린다."""

    @contextmanager
    def read_changed(_: Scenario, as_of: datetime) -> Iterator[psycopg.Connection]:
        set_as_of(conn, as_of)
        yield conn

    monkeypatch.setattr(_run, "read_posong", read_changed)
    return conn


def split_coverage_by_arm(conn: psycopg.Connection) -> None:
    """수집 기록을 그룹마다 한 줄로 나눈다(docs/infra-api/operis-database.md 3-1절).

    변경 파일(0004)을 이미 적용한 DB는 나뉘어 있어 그대로 둔다.
    """
    has_arm = conn.execute(
        "select from information_schema.columns where table_schema = 'experiment'"
        " and table_name = 'collection_day_coverage' and column_name = 'arm_code'"
    ).fetchone()
    if has_arm is not None:
        return
    conn.execute("""
        alter table experiment.collection_day_coverage
            drop constraint collection_day_coverage_pkey,
            add column arm_code text not null default 'A';
        insert into experiment.collection_day_coverage
            (experiment_id, coverage_date, stream, status, gap_from, gap_to, note, checked_at,
             arm_code)
        select experiment_id, coverage_date, stream, status, gap_from, gap_to, note, checked_at, 'B'
        from experiment.collection_day_coverage;
    """)
