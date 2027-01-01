import os
from collections.abc import Iterator

import psycopg
import pytest


@pytest.fixture
def db_url(monkeypatch: pytest.MonkeyPatch) -> str:
    """시연 DB의 주소. 없으면 건너뛴다. read_posong도 이 DB를 읽는다."""
    url = os.environ.get("TEST_DB_URL")
    if url is None:
        pytest.skip("TEST_DB_URL이 없어 시연 DB로 확인하지 못함")
    monkeypatch.setenv("AI_DB_URL", url)
    return url


@pytest.fixture
def conn(db_url: str) -> Iterator[psycopg.Connection]:
    """쓸 수 있는 연결. 끝나면 모두 되돌린다."""
    with psycopg.connect(db_url, dbname="posong_demo_offset") as conn:
        with conn.transaction(force_rollback=True):
            yield conn
