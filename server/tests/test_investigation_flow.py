"""1.27 점검의 조사를 가짜 AI 답으로 끝까지 돌린다. 도구는 시연 DB의 실제 값을 조회한다."""

import asyncio
import json
from collections.abc import Iterator
from contextlib import contextmanager
from copy import deepcopy
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from procrastinate import App
from procrastinate.testing import InMemoryConnector
from sqlalchemy import text
from sqlalchemy.orm import Session

from operis.agent.investigation.flow import _is_missing
from operis.agent.llm.schema import WrongFormat
from operis.contracts.investigation_request import InvestigationRequest
from operis.contracts.investigation_result import FAILED, Investigation, InvestigationResult
from operis.contracts.investigation_result_fakes import RESULT
from operis.contracts.tool_result import KST, Gap
from operis.contracts.tool_result_fakes import PRODUCT_VIEWS_HOME_BANNER
from operis.data_access.operis_db.investigation_jobs import enqueue_investigation, queued_at
from operis.data_access.operis_db.investigations import read_investigation
from operis.data_access.posong.connection import Scenario
from operis.data_access.tools.past_cases import past_cases
from operis.worker import run as worker
from operis.worker.investigation import run_investigation

FAKES = Path(__file__).parent / "fakes" / "investigation_offset_0127.json"
DAY = date(2027, 1, 27)
REQUEST = InvestigationRequest(
    experiment_id=1, target_date=DAY, request_text=None, requested_by=None, conversation_id=None
)


@pytest.fixture(autouse=True)
def fake_ai(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_FAKE_ANSWERS", str(FAKES))
    monkeypatch.delenv("LLM_CUT", raising=False)


def rows(session: Session, query: str, *values: Any) -> list[tuple[Any, ...]]:
    with session.begin():
        found = session.connection().exec_driver_sql(query, values)
        return [tuple(row) for row in found]


@pytest.fixture
def checked(session: Session) -> Session:
    """1.27 점검. 이미 점검한 DB면 그 줄을 쓴다."""
    with session.begin():
        session.connection().exec_driver_sql(
            """
            insert into experiment.daily_checks
                (experiment_id, target_date, run_at, as_of_at, status, streak_days)
            values (1, %s, %s, %s, 'watch', 2)
            on conflict do nothing
            """,
            (DAY, *[datetime(2027, 1, 28, 7, tzinfo=KST)] * 2),
        )
    return session


def run(session: Session) -> Investigation:
    investigation_id = run_investigation(session, "offset", REQUEST, job_id=31)
    assert investigation_id is not None
    saved = read_investigation(session, investigation_id)
    assert saved is not None
    return saved


def reasons(result: InvestigationResult) -> dict[str, str | None]:
    return {each.hypothesis_code: each.unverified_reason for each in result.hypotheses}


def last_run(session: Session) -> tuple[Any, ...]:
    query = (
        "select result, investigation_id, job_id from experiment.runs order by run_id desc limit 1"
    )
    return rows(session, query)[0]


def use_answers(path: Path, monkeypatch: pytest.MonkeyPatch, answers: list[Any]) -> None:
    path = path / "answers.json"
    path.write_text(json.dumps(answers), encoding="utf-8")
    monkeypatch.setenv("LLM_FAKE_ANSWERS", str(path))


def test_investigation_runs_to_the_end(checked: Session) -> None:
    saved = run(checked)

    assert saved.result is not None
    by_code = sorted(RESULT.hypotheses, key=lambda each: each.hypothesis_code)
    # 25일의 행동 기록이 빠졌지만 조사하는 27일은 온전하다.
    assert saved.result == RESULT.model_copy(update={"hypotheses": by_code})
    assert [(each.source, each.result.status) for each in saved.queries] == [
        ("product_sales", "ok"),
        ("product_sales", "ok"),
        ("product_views", "ok"),
        ("stock", "ok"),
        ("price_changes", "ok"),
        ("other_promotions", "ok"),
    ]
    # 근거가 가리키는 줄이 실제로 조회한 결과에 있다.
    found = {(q.seq_no, row.row_key) for q in saved.queries for row in q.result.rows}
    found |= {(q.seq_no, None) for q in saved.queries if not q.result.rows}
    refs = [ref for each in saved.result.hypotheses for ref in each.evidence.refs]
    refs += [ref for each in saved.result.sentences or [] for ref in each.refs]
    assert {(ref.query_no, ref.row_key) for ref in refs} <= found

    assert last_run(checked) == ("done", saved.investigation_id, 31)
    steps = rows(
        checked,
        "select seq_no, step, status from experiment.calls"
        " where run_id = (select max(run_id) from experiment.runs) order by seq_no",
    )
    assert [step for _, step, _ in steps] == [
        "hypotheses",
        *["choose_source", "judge"] * 4,
        "write_result",
    ]


def test_ai_sees_every_query_result(checked: Session) -> None:
    saved = run(checked)
    (body,) = rows(
        checked,
        "select request_body -> 'context' from experiment.calls where step = 'write_result'"
        " and run_id = (select max(run_id) from experiment.runs)",
    )[0]
    start, hypotheses, queries, action = body
    assert start["start"]["check"]["target_date"] == "2027-01-27"
    assert len(hypotheses["hypotheses"]) == 4
    assert [each["result"] for each in queries["queries"]] == [
        each.result.model_dump(mode="json") for each in saved.queries
    ]
    assert action == {"suggested_action": "keep_watching"}


@pytest.mark.parametrize(
    ("step", "queries"), [("hypotheses", 2), ("judge", 3), ("write_result", 6)]
)
def test_no_answer_closes_as_failed_and_keeps_queries(
    checked: Session, monkeypatch: pytest.MonkeyPatch, step: str, queries: int
) -> None:
    monkeypatch.setenv("TEST_MODE", "1")
    monkeypatch.setenv("LLM_CUT", json.dumps({"task": "investigation", "step": step}))
    saved = run(checked)
    assert saved.result == FAILED
    assert len(saved.queries) == queries
    assert last_run(checked)[:2] == ("failed", saved.investigation_id)


def test_broken_rule_in_the_answer_closes_as_failed(
    checked: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    answers = json.loads(FAKES.read_text(encoding="utf-8"))
    judged = next(each for each in answers if each["step"] == "judge")
    judged["response"]["answer"]["hypotheses"][0]["unverified_reason"] = "missing"
    use_answers(tmp_path, monkeypatch, answers)
    assert run(checked).result == FAILED


def test_error_in_code_also_closes_the_investigation(
    checked: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    use_answers(tmp_path, monkeypatch, [])
    with pytest.raises(LookupError):
        run_investigation(checked, "offset", REQUEST)
    closed = rows(
        checked,
        "select stop_reason from experiment.investigations order by investigation_id desc limit 1",
    )
    assert closed == [("failed",)]
    assert last_run(checked)[0] == "failed"


@pytest.mark.parametrize("wants_stop", [False, True], ids=["더 보려 함", "마지막에 멈추자고 함"])
def test_stops_after_twelve_queries(
    checked: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, wants_stop: bool
) -> None:
    with change_answers(tmp_path, monkeypatch) as answers:
        others = [each for each in answers if each["step"] in ("hypotheses", "write_result")]
        choose = next(each for each in answers if each["step"] == "choose_source")
        judge = next(each for each in answers if each["step"] == "judge")
        last = deepcopy(judge)
        last["response"]["answer"]["wants_stop"] = wants_stop
        answers[:] = [*others, *[choose, judge] * 9, choose, last]

    saved = run(checked)

    assert len(saved.queries) == 12
    assert saved.result is not None and saved.result.stop_reason == "query_limit"
    assert reasons(saved.result) == {
        "exposure_drop": None,
        "stockout": "query_limit",
        "price_change": "query_limit",
        "other_promo": "query_limit",
    }


def test_everything_explained_at_the_last_query_is_explained(
    checked: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with change_answers(tmp_path, monkeypatch) as answers:
        others = [each for each in answers if each["step"] in ("hypotheses", "write_result")]
        pairs = [each for each in answers if each["step"] in ("choose_source", "judge")]
        answers[:] = [*others, *pairs[:2] * 6, *pairs]
    saved = run(checked)
    assert len(saved.queries) == 12
    assert saved.result is not None and saved.result.stop_reason == "explained"


def test_ai_cannot_say_it_stopped_early(
    checked: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with change_answers(tmp_path, monkeypatch) as answers:
        judged = steps_of(answers, "judge")[0]["answer"]["hypotheses"]
        judged[1]["unverified_reason"] = "stopped_early"
    with pytest.raises(WrongFormat, match="unverified_reason"):
        run_investigation(checked, "offset", REQUEST)


def test_missed_hypotheses_are_filled_in(
    checked: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    answers = json.loads(FAKES.read_text(encoding="utf-8"))
    for each in answers:
        answer = each["response"]["answer"] or {}
        if "hypotheses" in answer:
            answer["hypotheses"] = answer["hypotheses"][:3]
    use_answers(tmp_path, monkeypatch, answers)

    result = run(checked).result

    assert result is not None and result.stop_reason == "no_more_data"
    (missed,) = [each for each in result.hypotheses if each.hypothesis_code == "other_promo"]
    assert (missed.status, missed.unverified_reason) == ("unverified", "stopped_early")


def edited(path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[list[Any]]:
    """가짜 답을 고쳐 쓴다."""
    answers = json.loads(FAKES.read_text(encoding="utf-8"))
    yield answers
    use_answers(path, monkeypatch, answers)


change_answers = contextmanager(edited)


def steps_of(answers: list[Any], step: str) -> list[Any]:
    return [each["response"] for each in answers if each["step"] == step]


def test_hypothesis_missed_later_keeps_its_status(
    checked: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with change_answers(tmp_path, monkeypatch) as answers:
        last = steps_of(answers, "judge")[-1]["answer"]
        last["hypotheses"] = [
            each for each in last["hypotheses"] if each["hypothesis_code"] != "exposure_drop"
        ]
    result = run(checked).result
    assert result is not None and result.stop_reason == "explained"
    assert RESULT.hypotheses[0] in result.hypotheses


def test_hypothesis_missed_at_the_limit_says_so(
    checked: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with change_answers(tmp_path, monkeypatch) as answers:
        others = [each for each in answers if each["step"] in ("hypotheses", "write_result")]
        choose = next(each for each in answers if each["step"] == "choose_source")
        judge = next(each for each in answers if each["step"] == "judge")
        judge["response"]["answer"]["hypotheses"].pop()
        answers[:] = [*others, *[choose, judge] * 10]
    result = run(checked).result
    assert result is not None and result.stop_reason == "query_limit"
    (missed,) = [each for each in result.hypotheses if each.hypothesis_code == "other_promo"]
    assert missed.unverified_reason == "query_limit"


def test_answering_instead_of_choosing_ends_the_search(
    checked: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with change_answers(tmp_path, monkeypatch) as answers:
        steps_of(answers, "choose_source")[1].update(answer={}, tool_call=None)
    saved = run(checked)
    assert saved.result is not None and saved.result.stop_reason == "no_more_data"
    assert len(saved.queries) == 3
    assert reasons(saved.result) == {
        "exposure_drop": None,
        "stockout": "stopped_early",
        "price_change": "stopped_early",
        "other_promo": "stopped_early",
    }
    (stockout,) = [each for each in saved.result.hypotheses if each.hypothesis_code == "stockout"]
    assert stockout.evidence.note == "조사가 일찍 멈춰 확인하지 못했습니다."


def test_new_hypothesis_without_a_tool_keeps_no_reason(
    checked: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with change_answers(tmp_path, monkeypatch) as answers:
        new = {"hypothesis_code": "weather", "label": "날씨", "expected": "따뜻했을 것"}
        steps_of(answers, "hypotheses")[0]["answer"]["hypotheses"].append(new)
        last = steps_of(answers, "judge")[-1]["answer"]["hypotheses"]
        last.append(
            {
                "hypothesis_code": "weather",
                "status": "unverified",
                "unverified_reason": None,
                "evidence": {"refs": [], "note": "날씨를 볼 도구가 없다."},
                "counter_evidence": {"result": "not_checked", "refs": [], "note": ""},
                "confirmed_issues": [],
            }
        )
    result = run(checked).result
    assert result is not None and reasons(result)["weather"] is None


def test_blank_open_questions_are_dropped(
    checked: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with change_answers(tmp_path, monkeypatch) as answers:
        steps_of(answers, "write_result")[0]["answer"]["open_questions"] = ["", " ", "모름"]
    result = run(checked).result
    assert result is not None and result.open_questions == ["모름"]


def test_confidential_record_cited_only_by_a_hypothesis_is_marked(
    checked: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with change_answers(tmp_path, monkeypatch) as answers:
        steps_of(answers, "choose_source")[3]["tool_call"] |= {"name": "past_cases", "params": {}}
        cases = past_cases("offset", datetime(2027, 1, 28, 7, tzinfo=KST), 1, 6).rows
        confidential = [
            row.row_key for row in cases if (row.values or {})["security_level"] == "대외비"
        ]
        refs = [{"query_no": 6, "row_key": key} for key in confidential]
        last = steps_of(answers, "judge")[-1]["answer"]["hypotheses"]
        last[3]["evidence"]["refs"] = refs or last[3]["evidence"]["refs"]
    result = run(checked).result
    assert result is not None and result.confidential_docs == confidential


@pytest.mark.parametrize(
    ("day", "missing"), [(24, False), (25, True), (26, False)], ids=["앞날", "빠진 날", "다음 날"]
)
def test_whole_missing_day_does_not_spill_over(day: int, missing: bool) -> None:
    gap = Gap(
        from_=datetime(2027, 1, 25, tzinfo=KST), to=datetime(2027, 1, 26, tzinfo=KST), arm="both"
    )
    result = PRODUCT_VIEWS_HOME_BANNER.model_copy(update={"gaps": [gap]})
    assert _is_missing(result, date(2027, 1, day)) is missing


def test_no_check_means_no_investigation(session: Session) -> None:
    request = REQUEST.model_copy(update={"target_date": date(2000, 1, 1)})
    assert run_investigation(session, "offset", request) is None


def test_real_ai_is_refused_until_answers_are_checked(
    checked: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = rows(checked, "select count(*) from experiment.investigations")
    monkeypatch.delenv("LLM_FAKE_ANSWERS")
    with pytest.raises(RuntimeError, match="답변 검사"):
        run_investigation(checked, "offset", REQUEST)
    assert rows(checked, "select count(*) from experiment.investigations") == before


def test_worker_runs_the_queued_investigation(
    checked: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    @contextmanager
    def session_for(_: Scenario) -> Iterator[Session]:
        yield checked

    monkeypatch.setattr(worker, "operis_session", session_for)
    app = App(connector=InMemoryConnector())
    worker.add_tasks(app, "offset")
    with app.open():
        job_id = enqueue_investigation(app, REQUEST)
    asyncio.run(app.run_worker_async(queues=["ai"], wait=False, install_signal_handlers=False))

    assert [job.status for job in app.job_manager.list_jobs()] == ["succeeded"]
    saved = rows(
        checked,
        "select job_id, stop_reason from experiment.investigations order by investigation_id desc"
        " limit 1",
    )
    assert saved == [(job_id, "explained")]
    assert last_run(checked)[::2] == ("done", job_id)


def test_queued_time_comes_from_the_library(session: Session) -> None:
    with session.begin():
        # 라이브러리의 트리거는 스키마 없이 이름만 쓴다.
        session.execute(text("set local search_path to experiment"))
        job_id = session.execute(
            text(
                "insert into procrastinate_jobs (queue_name, task_name) values ('ai', 'x')"
                " returning id"
            )
        ).scalar_one()
    at = queued_at(session, job_id)
    assert at is not None and abs(datetime.now(UTC) - at) < timedelta(minutes=5)
    assert queued_at(session, 0) is None


def test_ai_worker_does_not_start_with_real_ai(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LLM_FAKE_ANSWERS")
    monkeypatch.setattr(worker, "run_worker", None)
    with pytest.raises(RuntimeError, match="답변 검사"):
        worker.main("ai")
