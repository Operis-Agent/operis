"""Operis DB에 쓰는 연결. 회사 DB는 posong/connection.py의 읽기 전용 연결로 읽는다."""

import os
from collections.abc import Iterator
from contextlib import contextmanager
from typing import get_args

import psycopg

from operis.data_access.posong.connection import Scenario


@contextmanager
def write_operis(scenario: Scenario) -> Iterator[psycopg.Connection]:
    """문장마다 바로 저장된다. 함께 저장할 것은 conn.transaction()으로 묶는다."""
    if scenario not in get_args(Scenario):
        raise ValueError(f"없는 시연 상황입니다: {scenario}")
    with psycopg.connect(
        os.environ["APP_DB_URL"],
        dbname=f"posong_demo_{scenario}",
        connect_timeout=5,
        autocommit=True,
    ) as conn:
        yield conn
