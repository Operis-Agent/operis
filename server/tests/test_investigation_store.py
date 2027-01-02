from datetime import date, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy.orm import Session

from operis.contracts.investigation_request import InvestigationRequest
from operis.contracts.investigation_result import FAILED
from operis.contracts.investigation_result_fakes import (
    CONFIRMED_STOCKOUT,
    INVESTIGATION,
    QUERIES,
    RESULT,
)
from operis.contracts.tool_result import KST, QueryStatus, ToolResult
from operis.contracts.tool_result_fakes import STOCK_SOLD_OUT
from operis.data_access.operis_db.investigations import (
    finish_investigation,
    read_investigation,
    save_query,
    start_investigation,
)
from operis.data_access.operis_db.orm import session_on
from operis.data_access.operis_db.runs import finish_run, start_run


def sql(session: Session, query: str, values: Any = ()) -> Any:
    """한 줄을 돌려주는 SQL."""
    with session.begin():
        return tuple(session.connection().exec_driver_sql(query, values).one())


def add_check(session: Session, day: date, status: str = "watch") -> int:
    row = sql(
        session,
        """
        insert into experiment.daily_checks
            (experiment_id, target_date, run_at, as_of_at, status, issue_reason)
        values (1, %(day)s, %(as_of)s, %(as_of)s, %(status)s, %(reason)s)
        returning check_id
        """,
        {
            "day": day,
            "as_of": datetime(day.year, day.month, day.day, 7, tzinfo=KST) + timedelta(days=1),
            "status": status,
            "reason": "주문 기록이 빠짐" if status == "data_issue" else None,
        },
    )
    return row[0]


# 시연의 점검과 겹치지 않는 날
DAY = date(2000, 1, 5)


def request(day: date = DAY) -> InvestigationRequest:
    return InvestigationRequest(
        experiment_id=1, target_date=day, request_text=None, requested_by=None, conversation_id=None
    )


def start(session: Session, day: date = DAY) -> int:
    investigation_id = start_investigation(session, request(day), job_id=31)
    assert investigation_id is not None
    return investigation_id


def test_saved_investigation_is_read_back(session: Session) -> None:
    check_id = add_check(session, DAY)
    investigation_id = start(session)

    running = read_investigation(session, investigation_id)
    assert running is not None
    assert (running.check_id, running.job_id) == (check_id, 31)
    assert (running.result, running.queries) == (None, [])

    for query in QUERIES:
        save_query(
            session,
            investigation_id,
            source=query.source,
            params=query.params,
            selection_reason=query.selection_reason,
            result=query.result,
            duration_ms=12,
        )
    with_issue = RESULT.hypotheses[1].model_copy(update={"confirmed_issues": [CONFIRMED_STOCKOUT]})
    hypotheses = sorted(
        [RESULT.hypotheses[0], with_issue, *RESULT.hypotheses[2:]], key=lambda h: h.hypothesis_code
    )
    result = RESULT.model_copy(
        update={"hypotheses": hypotheses, "confidential_docs": ["지난 행사 기록"]}
    )
    assert finish_investigation(session, investigation_id, result)

    saved = read_investigation(session, investigation_id)
    assert saved is not None and saved.finished_at is not None
    assert saved.result == result
    same_time = {"queried_at": INVESTIGATION.started_at}
    assert [each.model_copy(update=same_time) for each in saved.queries] == [
        each.model_copy(update=same_time) for each in QUERIES
    ]
    texts = sql(
        session,
        "select observed, suggested_action_text, contains_confidential"
        " from experiment.investigations where investigation_id = %s",
        (investigation_id,),
    )
    assert texts == (
        "홈 배너로 들어온 1인당 상세 조회는 A 0.021회, B 0.213회입니다.",
        "배너는 종료일까지 그대로 두고 지켜보세요. 내일 아침 점검에서 이어지는지 다시 확인합니다.",
        True,
    )


def test_marketer_request_is_saved(session: Session) -> None:
    add_check(session, DAY, "no_signal")
    row = sql(
        session,
        "insert into experiment.conversations (kind, title) values ('assistant', '대화')"
        " returning conversation_id",
    )
    asked = request().model_copy(
        update={
            "request_text": "검색 쪽을 더 봐 줘",
            "requested_by": "marketer.kim",
            "conversation_id": row[0],
        }
    )
    investigation_id = start_investigation(session, asked, job_id=None)
    assert investigation_id is not None
    saved = read_investigation(session, investigation_id)
    assert saved is not None
    assert (saved.question_text, saved.asked_by, saved.conversation_id) == (
        "검색 쪽을 더 봐 줘",
        "marketer.kim",
        row[0],
    )


def test_no_investigation_without_a_usable_check(session: Session) -> None:
    assert start_investigation(session, request(), job_id=None) is None
    add_check(session, DAY, "data_issue")
    assert start_investigation(session, request(), job_id=None) is None


def test_failed_keeps_the_queries_and_closed_is_not_overwritten(session: Session) -> None:
    add_check(session, DAY)
    investigation_id = start(session)
    save_query(
        session,
        investigation_id,
        source="stock",
        params={"period_from": "어제"},
        selection_reason="품절을 본다.",
        result=STOCK_SOLD_OUT.model_copy(update={"query_no": 1}),
        duration_ms=0,
    )
    assert finish_investigation(session, investigation_id, FAILED)
    assert not finish_investigation(session, investigation_id, RESULT)

    saved = read_investigation(session, investigation_id)
    assert saved is not None and saved.result == FAILED
    assert [(each.period_from, each.period_to) for each in saved.queries] == [(None, None)]


def test_previous_is_the_latest_finished_day_not_after(session: Session) -> None:
    days = [DAY + timedelta(days=each) for each in range(5)]
    for day in days:
        add_check(session, day)
    first, second, failed, later = (start(session, days[each]) for each in (0, 1, 2, 4))
    for each in (later, second, first):
        finish_investigation(session, each, RESULT)
    finish_investigation(session, failed, FAILED)

    def previous(day: date) -> int | None:
        saved = read_investigation(session, start(session, day))
        assert saved is not None
        return saved.prev_investigation_id

    assert previous(days[3]) == second
    # 같은 날을 다시 조사하면 그날의 앞선 조사를 이어받는다.
    assert previous(days[1]) == second


def test_run_is_closed_once(session: Session) -> None:
    add_check(session, DAY)
    investigation_id = start(session)
    run_id = start_run(
        session,
        job="investigation",
        as_of=INVESTIGATION.started_at,
        experiment_id=1,
        job_id=31,
        queued_at=None,
    )
    finish_run(session, run_id, result="done", investigation_id=investigation_id)
    finish_run(session, run_id, result="failed", investigation_id=None)
    row = sql(
        session,
        "select result, investigation_id, ended_at >= started_at from experiment.runs"
        " where run_id = %s",
        (run_id,),
    )
    assert row == ("done", investigation_id, True)


@pytest.mark.parametrize("status", ["invalid_input", "query_failed", "permission_denied"])
@pytest.mark.parametrize(
    ("period_from", "period_to"), [("2027-01-21", "9999-12-31"), ("0001-01-01", "2027-01-27")]
)
def test_failed_query_keeps_only_what_the_tool_accepted(
    session: Session, status: QueryStatus, period_from: str, period_to: str
) -> None:
    add_check(session, DAY)
    investigation_id = start(session)
    refused = ToolResult(
        query_no=1,
        status=status,
        rows=[],
        product_names=None,
        shared_by_both=None,
        conditions={"size_code": None, "period_from": period_from, "period_to": period_to},
        as_of=INVESTIGATION.started_at,
        sources=[],
        gaps=None,
        next_action="조건을 고쳐 다시 조회하세요.",
    )
    save_query(
        session,
        investigation_id,
        source="stock",
        params={
            "CUS-000002": True,
            "size_code": "CUS-000001",
            "period_from": period_from,
            "period_to": period_to,
        },
        selection_reason=" \0",
        result=refused,
        duration_ms=0,
    )
    saved = read_investigation(session, investigation_id)
    assert saved is not None
    (query,) = saved.queries
    assert query.params == refused.conditions
    assert (query.period_from, query.period_to) == (None, None)
    assert query.selection_reason == "(이유를 적지 않음)"


def test_closing_at_an_earlier_time_is_allowed(session: Session) -> None:
    add_check(session, DAY)
    investigation_id = start(session)
    with session.begin(), session_on(session.connection(), datetime(2000, 1, 1, tzinfo=KST)) as old:
        assert finish_investigation(old, investigation_id, FAILED)
    saved = read_investigation(session, investigation_id)
    assert saved is not None and saved.finished_at == saved.started_at
