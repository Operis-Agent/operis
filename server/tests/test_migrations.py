from collections.abc import Iterator
from pathlib import Path
from typing import get_args

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import Connection, create_engine, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.pool import NullPool

from operis.data_access.posong.connection import Scenario

CONFIG = Config(toml_file=Path(__file__).parents[1] / "pyproject.toml")

# 회사 DB의 테이블과 뷰의 칸. 우리가 바꾸는 experiment 스키마는 뺀다.
_COMPANY_COLUMNS = """
select table_schema, table_name, column_name, data_type, is_nullable, column_default
from information_schema.columns
where table_schema not in ('experiment', 'information_schema') and table_schema !~ '^pg_'
order by 1, 2, 3
"""


@pytest.fixture(params=get_args(Scenario))
def migrated(db_url: str, request: pytest.FixtureRequest) -> Iterator[Connection]:
    """변경을 모두 적용한 연결. 이미 적용한 DB에서도 돌고, 끝나면 되돌린다."""
    name = f"posong_demo_{request.param}"
    with psycopg.connect(db_url, dbname="postgres") as conn:
        if conn.execute("select from pg_database where datname = %s", [name]).fetchone() is None:
            pytest.skip(f"{name}이 없어 확인하지 못함")
    engine = create_engine(
        "postgresql+psycopg://",
        creator=lambda: psycopg.connect(db_url, dbname=name),
        poolclass=NullPool,
    )
    with engine.connect() as conn:
        before = conn.execute(text(_COMPANY_COLUMNS)).all()
        CONFIG.attributes["connection"] = conn
        command.upgrade(CONFIG, "head")
        assert conn.execute(text(_COMPANY_COLUMNS)).all() == before
        yield conn
        conn.rollback()


def test_migrations_have_one_head() -> None:
    assert len(ScriptDirectory.from_config(CONFIG).get_heads()) == 1


def test_only_promo_products_get_the_approved_discount(migrated: Connection) -> None:
    migrated.execute(text("set local role operis_reader"))
    rows = migrated.execute(
        text(
            "select role, discount_bps, count(*) from experiment.experiment_products"
            " group by 1, 2 order by 1"
        )
    ).all()
    is_pre = migrated.execute(text("select current_database()")).scalar() == "posong_demo_pre"
    assert rows == ([] if is_pre else [("comparison", None, 8), ("promo", 1500, 5)])


@pytest.mark.parametrize("migrated", ["offset"], indirect=True)
@pytest.mark.parametrize(
    "change",
    [
        "discount_bps = null where role = 'promo'",
        "discount_bps = 0 where role = 'comparison'",
        "discount_bps = 10001 where role = 'promo'",
    ],
)
def test_wrong_discount_is_rejected(migrated: Connection, change: str) -> None:
    # 승인한 판은 트리거가 먼저 막으므로 잠깐 끄고 칸의 조건만 본다.
    migrated.execute(text("alter table experiment.experiment_products disable trigger user"))
    with pytest.raises(IntegrityError, match="experiment_products_discount_"):
        migrated.execute(text("update experiment.experiment_products set " + change))
