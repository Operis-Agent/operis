from datetime import datetime, timedelta
from typing import get_args

import psycopg
import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError, InvalidRequestError
from sqlalchemy.orm import Session

from operis.contracts.llm_call import CallStatus, LlmTask
from operis.contracts.run_log import CallRecord
from operis.contracts.tool_result import KST
from operis.data_access.operis_db.calls import Call, save_call
from operis.data_access.operis_db.orm import operis_session, session_on

AS_OF = datetime(2027, 1, 28, 7, tzinfo=KST)


@pytest.fixture
def run_id(session: Session) -> int:
    with session.begin():
        return session.execute(
            text("insert into experiment.runs (job, as_of) values ('chat', now()) returning run_id")
        ).scalar_one()


def record(run_id: int, seq_no: int = 1) -> CallRecord:
    return CallRecord(
        run_id=run_id,
        seq_no=seq_no,
        step="choose_source",
        task="investigation",
        model="gemini-3.6-flash",
        prompt_name="investigation.plan",
        prompt_version="v3",
        tokens_in=None,
        tokens_out=0,
        latency_ms=2100,
        status="ok",
        request_body={"prompt": "볼 자료를 고른다.", "context": []},
        response_body={"answer": {"answer_text": "글"}},
    )


def saved(session: Session, run_id: int) -> list[CallRecord]:
    with session.begin():
        calls = session.scalars(select(Call).where(Call.run_id == run_id).order_by(Call.seq_no))
        return [CallRecord.model_validate(call, from_attributes=True) for call in calls]


def test_calls_are_saved_for_every_task_and_status(session: Session, run_id: int) -> None:
    kinds = [(task, status) for task in get_args(LlmTask) for status in get_args(CallStatus)]
    records = [
        record(run_id, seq_no).model_copy(
            update={"task": task, "status": status}
            | ({} if status == "ok" else {"response_body": None})
        )
        for seq_no, (task, status) in enumerate(kinds, start=1)
    ]
    for each in records:
        save_call(session, each)

    assert saved(session, run_id) == records
    with session.begin():
        unanswered = text(
            "select count(*) from experiment.calls where run_id = :id and response_body is null"
        )
        assert session.scalar(unanswered, {"id": run_id}) == 30


def test_characters_the_db_refuses_do_not_lose_the_call(session: Session, run_id: int) -> None:
    broken = record(run_id).model_copy(
        update={
            "request_body": {"context": ["글\0"]},
            "response_body": {"answer_text": "글\ud800", "역슬래시": "\\u0000"},
        }
    )
    save_call(session, broken)
    (kept,) = saved(session, run_id)
    assert kept.request_body == {"context": ["글"]}
    assert kept.response_body == {"answer_text": "글?", "역슬래시": "\\u0000"}


def test_call_stays_when_later_work_is_rolled_back(session: Session, run_id: int) -> None:
    save_call(session, record(run_id))
    with pytest.raises(RuntimeError), session.begin():
        session.add(Call(**record(run_id, 2).model_dump()))
        session.flush()
        raise RuntimeError
    assert [each.seq_no for each in saved(session, run_id)] == [1]


def test_commit_in_a_test_does_not_reach_the_db(session: Session, run_id: int, db_url: str) -> None:
    save_call(session, record(run_id))
    with psycopg.connect(db_url, dbname="posong_demo_offset") as other:
        query = "select count(*) from experiment.calls where run_id = %s"
        assert other.execute(query, [run_id]).fetchone() == (0,)


def test_every_transaction_uses_the_given_clock(session: Session) -> None:
    clock = text("select experiment.clock()")
    with session.begin(), session_on(session.connection(), AS_OF) as fixed:
        for _ in range(2):
            with fixed.begin():
                assert fixed.scalar(clock) == AS_OF


def test_demo_clock_is_used_without_a_given_time(session: Session) -> None:
    with session.begin():
        now, demo = session.execute(
            text("select experiment.clock(), experiment.demo_as_of()")
        ).one()
    assert abs(now - demo) < timedelta(seconds=5)


def test_no_clock_is_an_error(session: Session) -> None:
    with session.begin():
        connection = session.connection()
        connection.execute(text("delete from experiment.demo_clock"))
        with session_on(connection) as other:
            with pytest.raises(RuntimeError, match="기준 시각"), other.begin():
                other.scalar(text("select 1"))
            with pytest.raises(InvalidRequestError):
                other.scalar(text("select 1"))


def test_session_opens_the_chosen_database(db_url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_DB_URL", db_url)
    with operis_session("offset", AS_OF) as session, session.begin():
        assert session.scalar(text("select current_database()")) == "posong_demo_offset"
    with operis_session("offset", AS_OF) as session, session.begin():
        with pytest.raises(DBAPIError) as caught:
            session.execute(text("select cast(:value as int)"), {"value": "질문의 글"})
        assert "SQL parameters hidden" in str(caught.value)
    with pytest.raises(ValueError, match="시간대"):
        operis_session("offset", datetime(2027, 1, 28))
