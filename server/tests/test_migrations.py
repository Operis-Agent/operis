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


@pytest.mark.parametrize(
    ("table", "allowed"),
    [
        ("conversations", False),
        ("runs", False),
        ("calls", False),
        ("answer_check_failures", False),
        ("procrastinate_jobs", False),
        ("users", False),
        ("record_drafts", False),
        ("removed_products", False),
        ("experiment_version_promotions", True),
        ("experiment_plan_drafts", True),
        ("substitute_confirmations", True),
        ("document_chunks", True),
    ],
)
def test_reader_reads_only_tables_for_tools(
    migrated: Connection, table: str, allowed: bool
) -> None:
    query = "select has_table_privilege('operis_reader', :table, 'select')"
    assert migrated.execute(text(query), {"table": f"experiment.{table}"}).scalar() is allowed


def test_coverage_has_the_same_row_for_each_group(migrated: Connection) -> None:
    rows = migrated.execute(
        text(
            "select arm_code, count(*), count(*) filter (where status <> 'complete'),"
            " md5(string_agg((to_jsonb(c) - 'arm_code')::text, ',' order by stream, coverage_date))"
            " from experiment.collection_day_coverage c group by 1 order by 1"
        )
    ).all()
    name = migrated.execute(text("select current_database()")).scalar()
    if name == "posong_demo_pre":
        assert rows == []
        return
    a, b = rows
    partial = 1 if name in ("posong_demo_offset", "posong_demo_gap") else 0
    assert (a[0], b[0]) == ("A", "B")
    assert a[1:] == b[1:]
    assert a[1:3] == (28, partial)


@pytest.mark.parametrize("migrated", ["offset"], indirect=True)
@pytest.mark.parametrize("arm", ["'both'", "null", "default", "'A'"])
def test_wrong_coverage_group_is_rejected(migrated: Connection, arm: str) -> None:
    # 'A'는 이미 있는 줄과 겹친다.
    with pytest.raises(IntegrityError):
        migrated.execute(
            text(
                "insert into experiment.collection_day_coverage"
                " (experiment_id, coverage_date, stream, status, arm_code)"
                f" values (1, '2027-01-21', 'event', 'complete', {arm})"
            )
        )


def test_approved_versions_have_decision_criteria(migrated: Connection) -> None:
    rows = migrated.execute(
        text(
            "select decision_criteria from experiment.experiment_versions"
            " where approved_at is not null"
        )
    ).all()
    is_pre = migrated.execute(text("select current_database()")).scalar() == "posong_demo_pre"
    assert len(rows) == (0 if is_pre else 1)
    for (criteria,) in rows:
        assert criteria["metrics"] == ["promo", "total", "nonpromo"]
        assert len(criteria["rules"]) == 6


# 승인하지 않은 새 판과 새 테이블마다 한 줄. 이미 줄이 있는 DB에서도 들어가게 겹치지 않는 값을 쓴다.
_PLAN_AND_RECORD = """
with experiment as (
    insert into experiment.experiments (experiment_code, campaign_id, slot_id, name, created_by)
    select 'TEST-0005', campaign_id, slot_id, '시험', 'test' from experiment.experiments limit 1
    returning experiment_id
),
version as (
    insert into experiment.experiment_versions
        (experiment_id, version_no, starts_at, ends_at, created_by)
    select experiment_id, 1, '2000-01-01', '2000-01-15', 'test' from experiment
    returning version_id
),
promotion as (
    insert into experiment.experiment_version_promotions
    select version_id, (select min(promotion_id) from marketing.promotions) from version
),
plan as (
    insert into experiment.experiment_plan_drafts
        (experiment_id, draft_no, min_lift_amount, min_lift_reason, comparison_products)
    select experiment_id, 1, 4000, '1인당 평균 결제액의 5%', '[]' from experiment
),
record as (
    insert into experiment.record_drafts
        (experiment_id, metrics, ai_recommendation, empty_reasons, as_of_at)
    select experiment_id, '{}', 'hold', '{}', '2000-01-15' from experiment
),
removed as (
    insert into experiment.removed_products (experiment_id, product_id, removed_at, created_by)
    select experiment_id, (select min(product_id) from catalog.products), '2000-01-02', 'test'
    from experiment
),
confirmation as (
    insert into experiment.substitute_confirmations
        (doc_as_of, confirmation_code, base_product_id, target_product_id,
         direction, status, valid_from, valid_to, confirmed_on)
    select '2000-01-01', 'TEST', min(product_id), max(product_id),
        'both', 'confirmed', '2000-01-01', '2000-02-29', '2000-01-01'
    from catalog.products
),
chunk as (
    insert into experiment.document_chunks
    select 'TEST/v1/1/1', 1, 'TEST', '시험 문서', '제1조', 'v1', '2000-01-01', '일반',
        '찾을 글', '읽을 글', array_fill(0.1, array[1024])::vector
)
insert into experiment.users
values ('test', 'test@example.com', '시험', 'promo_marketer', 'hash')
"""


@pytest.fixture
def plan_and_record(migrated: Connection) -> Connection:
    migrated.execute(text(_PLAN_AND_RECORD))
    return migrated


@pytest.mark.parametrize("migrated", ["offset"], indirect=True)
@pytest.mark.parametrize(
    "change",
    [
        "experiment_versions set decision_criteria = 'null'",
        "substitute_confirmations set direction = null",
        "substitute_confirmations set status = 'not_substitute'",
        "substitute_confirmations set target_product_id = base_product_id",
        "substitute_confirmations set valid_to = '1999-12-31'",
        "document_chunks set security_level = '비밀'",
        "users set email = 'Test@example.com'",
        "users set role = 'admin'",
    ],
)
def test_wrong_plan_or_document_is_rejected(plan_and_record: Connection, change: str) -> None:
    mine = {
        "experiment_versions": "created_by = 'test'",
        "substitute_confirmations": "confirmation_code = 'TEST'",
        "document_chunks": "doc_code = 'TEST'",
        "users": "user_id = 'test'",
    }[change.split()[0]]
    with pytest.raises(IntegrityError, match="check constraint"):
        plan_and_record.execute(text(f"update experiment.{change} where {mine}"))


@pytest.mark.parametrize("migrated", ["offset"], indirect=True)
def test_approval_needs_decision_criteria(plan_and_record: Connection) -> None:
    with pytest.raises(IntegrityError, match="approved_criteria_check"):
        plan_and_record.execute(
            text(
                "update experiment.experiment_versions set approved_by = 'test',"
                " approved_at = '1999-12-31', min_lift_amount = 4000,"
                " required_n_status = 'not_computable' where created_by = 'test'"
            )
        )


@pytest.mark.parametrize("migrated", ["offset"], indirect=True)
def test_only_an_existing_draft_can_be_applied(plan_and_record: Connection) -> None:
    change = (
        "update experiment.experiment_versions set applied_draft_no = {} where created_by = 'test'"
    )
    plan_and_record.execute(text(change.format(1)))
    with pytest.raises(IntegrityError, match="applied_draft_fkey"):
        plan_and_record.execute(text(change.format(2)))


@pytest.mark.parametrize("migrated", ["offset"], indirect=True)
def test_plan_draft_has_both_amount_and_reason(plan_and_record: Connection) -> None:
    with pytest.raises(IntegrityError, match="min_lift_check"):
        plan_and_record.execute(
            text(
                "insert into experiment.experiment_plan_drafts"
                " (experiment_id, draft_no, min_lift_amount, comparison_products)"
                " select experiment_id, 2, 4000, '[]' from experiment.experiment_plan_drafts"
            )
        )


@pytest.mark.parametrize("migrated", ["offset"], indirect=True)
@pytest.mark.parametrize(("metrics", "funnel"), [("null", "{}"), ("[]", "{}"), ("{}", "null")])
def test_wrong_record_draft_is_rejected(
    plan_and_record: Connection, metrics: str, funnel: str
) -> None:
    with pytest.raises(IntegrityError, match="check constraint"):
        plan_and_record.execute(
            text(
                "insert into experiment.record_drafts"
                " (experiment_id, metrics, funnel, ai_recommendation, empty_reasons, as_of_at)"
                f" select experiment_id, '{metrics}', '{funnel}', 'hold', '{{}}', as_of_at"
                " from experiment.record_drafts"
            )
        )


@pytest.mark.parametrize("migrated", ["offset"], indirect=True)
@pytest.mark.parametrize("table", ["experiment_plan_drafts", "record_drafts", "removed_products"])
@pytest.mark.parametrize(
    "change", ["update experiment.{} set experiment_id = 0", "delete from experiment.{}"]
)
def test_drafts_and_removed_products_reject_changes(
    plan_and_record: Connection, table: str, change: str
) -> None:
    with pytest.raises(DBAPIError, match="추가만 할 수 있다"):
        plan_and_record.execute(text(change.format(table)))


@pytest.mark.parametrize("migrated", ["offset"], indirect=True)
def test_promotions_of_approved_version_are_frozen(plan_and_record: Connection) -> None:
    # 승인 전의 판에는 _PLAN_AND_RECORD가 이미 넣었다.
    with pytest.raises(DBAPIError, match="바꿀 수 없다"):
        plan_and_record.execute(
            text(
                "insert into experiment.experiment_version_promotions"
                " select v.version_id, p.promotion_id"
                " from experiment.experiment_versions v, marketing.promotions p"
                " where v.approved_at is not null"
            )
        )
