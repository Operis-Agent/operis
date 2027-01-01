from collections.abc import Iterator
from pathlib import Path
from typing import get_args

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import Connection, create_engine, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.pool import NullPool

from operis.contracts.llm_call import CallStatus, LlmTask
from operis.contracts.run_log import CallRecord
from operis.data_access.operis_db.calls import save_call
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


# 조사 하나와 실행 하나를 저장하는 데 필요한 줄. 이미 점검과 대화가 있는 DB에서도 들어가게
# 점검은 시연에 없는 날짜로 넣고, 그 실험의 조사 업무가 있으면 그 줄을 쓴다.
_ONE_RUN = """
with experiment as (select min(experiment_id) as id from experiment.experiments),
conversation as (
    insert into experiment.conversations (kind, experiment_id, title)
    select 'task', id, '자기잠식 조사' from experiment
    on conflict (experiment_id) do update set title = excluded.title
    returning conversation_id
),
checked as (
    insert into experiment.daily_checks (experiment_id, target_date, run_at, as_of_at, status)
    select id, '2000-01-01', '2000-01-02 06:00+09', '2000-01-02 07:00+09', 'watch'
    from experiment returning check_id
),
investigation as (
    insert into experiment.investigations
        (kind, experiment_id, check_id, question_text, asked_by, conversation_id, job_id, sentences)
    select 'investigation', experiment.id, check_id, '검색 쪽을 더 봐 줘', 'marketer',
        conversation_id, 1, '[]'
    from experiment, conversation, checked returning investigation_id
),
query as (
    insert into experiment.investigation_queries
        (investigation_id, seq_no, source, selection_reason, duration_ms)
    select investigation_id, 1, 'stock', '품절을 본다', 12 from investigation
),
hypothesis as (
    insert into experiment.investigation_hypotheses
        (investigation_id, hypothesis_code, label, status, unverified_reason,
         expected, evidence, counter_evidence, confirmed_issues)
    select investigation_id, 'exposure_drop', '볼 기회 감소', 'unverified', 'missing',
        'A에서만 유입이 줄었을 것', '{"refs": [], "note": ""}',
        '{"result": "not_checked", "refs": [], "note": ""}', '[]'
    from investigation
),
run as (
    insert into experiment.runs (job, as_of, investigation_id, started_at)
    select 'investigation', '2000-01-02 07:00+09', investigation_id, now()
    from investigation returning run_id
),
call as (
    insert into experiment.calls
        (run_id, seq_no, step, task, model, prompt_name, prompt_version,
         latency_ms, status, request_body)
    select run_id, 1, 'plan', 'investigation', 'model', 'investigation.plan', 'v1', 900, 'ok', '{}'
    from run
)
insert into experiment.answer_check_failures (run_id, round, check_name, reason)
select run_id, 1, 'confidential', '대외비' from run
"""


@pytest.fixture
def one_run(migrated: Connection) -> Connection:
    migrated.execute(text(_ONE_RUN))
    return migrated


@pytest.mark.parametrize("migrated", ["offset"], indirect=True)
@pytest.mark.parametrize(
    "change",
    [
        "conversations set kind = 'assistant'",
        "investigations set check_id = null",
        "investigations set experiment_id = null",
        "investigations set kind = 'chat_answer', conversation_id = null",
        "investigations set kind = 'chat_answer', question_text = null",
        "investigations set sentences = 'null'",
        "investigation_hypotheses set status = 'kept'",
        "investigation_hypotheses set unverified_reason = 'unknown'",
        "investigation_hypotheses set confirmed_issues = '{}'",
        "runs set result = 'failed'",
        "runs set ended_at = now()",
        "runs set job = 'record_draft'",
    ],
)
def test_wrong_investigation_or_run_is_rejected(one_run: Connection, change: str) -> None:
    with pytest.raises(IntegrityError, match="check constraint"):
        one_run.execute(text("update experiment." + change))


@pytest.mark.parametrize("migrated", ["offset"], indirect=True)
def test_run_can_be_closed(one_run: Connection) -> None:
    one_run.execute(text("update experiment.runs set ended_at = now(), result = 'done'"))


@pytest.mark.parametrize("migrated", ["offset"], indirect=True)
@pytest.mark.parametrize(
    "row",
    [
        "conversations (kind, experiment_id, title)"
        " select kind, experiment_id, title from experiment.conversations",
        # 답 전체가 걸려 문장 번호가 비어 있어도 두 번 들어가지 않는다.
        "answer_check_failures (run_id, round, check_name, reason)"
        " select run_id, round, check_name, reason from experiment.answer_check_failures",
    ],
)
def test_same_row_is_rejected(one_run: Connection, row: str) -> None:
    with pytest.raises(IntegrityError, match="unique constraint"):
        one_run.execute(text("insert into experiment." + row))


@pytest.mark.parametrize("migrated", ["offset"], indirect=True)
@pytest.mark.parametrize("table", ["calls", "answer_check_failures"])
@pytest.mark.parametrize(
    "change", ["update experiment.{} set run_id = 0", "delete from experiment.{}"]
)
def test_append_only_tables_reject_changes(one_run: Connection, table: str, change: str) -> None:
    with pytest.raises(DBAPIError, match="추가만 할 수 있다"):
        one_run.execute(text(change.format(table)))


@pytest.mark.parametrize("table", ["conversations", "runs", "calls", "answer_check_failures"])
def test_reader_cannot_read_new_tables(migrated: Connection, table: str) -> None:
    query = "select has_table_privilege('operis_reader', :table, 'select')"
    assert migrated.execute(text(query), {"table": f"experiment.{table}"}).scalar() is False


@pytest.mark.parametrize("migrated", ["offset"], indirect=True)
def test_calls_are_saved_for_every_task_and_status(one_run: Connection) -> None:
    run_id = one_run.execute(text("select max(run_id) from experiment.runs")).scalar_one()
    conn = one_run.connection.driver_connection
    assert isinstance(conn, psycopg.Connection)
    kinds = [(task, status) for task in get_args(LlmTask) for status in get_args(CallStatus)]
    records = [
        CallRecord(
            run_id=run_id,
            seq_no=seq_no,
            step="choose_source",
            task=task,
            model="gemini-3.6-flash",
            prompt_name="investigation.plan",
            prompt_version="v3",
            tokens_in=None,
            tokens_out=0,
            latency_ms=2100,
            status=status,
            request_body={"prompt": "볼 자료를 고른다.", "context": []},
            response_body={"answer": {"answer_text": "글"}} if status == "ok" else None,
        )
        for seq_no, (task, status) in enumerate(kinds, start=2)
    ]
    for record in records:
        save_call(conn, record)

    rows = one_run.execute(
        text(
            "select * from experiment.calls where run_id = :run_id and seq_no > 1 order by seq_no"
        ),
        {"run_id": run_id},
    ).mappings()
    assert [CallRecord.model_validate(dict(row)) for row in rows] == records
    unanswered = text(
        "select count(*) from experiment.calls where run_id = :run_id and response_body is null"
    )
    assert one_run.execute(unanswered, {"run_id": run_id}).scalar() == 31


@pytest.mark.parametrize("migrated", ["offset"], indirect=True)
def test_characters_jsonb_refuses_do_not_lose_the_call(one_run: Connection) -> None:
    run_id = one_run.execute(text("select max(run_id) from experiment.runs")).scalar_one()
    conn = one_run.connection.driver_connection
    assert isinstance(conn, psycopg.Connection)
    record = CallRecord(
        run_id=run_id,
        seq_no=2,
        step="write_result",
        task="investigation",
        model="gemini-3.6-flash",
        prompt_name="investigation.plan",
        prompt_version="v3",
        tokens_in=None,
        tokens_out=None,
        latency_ms=0,
        status="ok",
        request_body={"context": ["글\0"]},
        response_body={"answer": {"answer_text": "글\ud800", "역슬래시": "\\u0000"}},
    )
    save_call(conn, record)
    saved = one_run.execute(
        text(
            "select request_body, response_body from experiment.calls where seq_no = 2"
            " and run_id = :run_id"
        ),
        {"run_id": run_id},
    ).one()
    assert saved == (
        {"context": ["글"]},
        {"answer": {"answer_text": "글?", "역슬래시": "\\u0000"}},
    )
