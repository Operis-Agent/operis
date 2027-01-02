"""알림과 조사 API. 점검과 조사를 시연 DB에 넣고 끝나면 되돌린다."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Connection, text
from sqlalchemy.orm import Session

from operis.api import common
from operis.api.main import app
from operis.contracts.investigation_request import InvestigationRequest
from operis.contracts.investigation_result import FAILED
from operis.contracts.investigation_result_fakes import QUERIES, RESULT
from operis.contracts.tool_result import KST
from operis.data_access.operis_db.daily_checks import DailyCheck, DailyCheckMetric
from operis.data_access.operis_db.investigations import (
    finish_investigation,
    save_query,
    start_investigation,
)
from operis.data_access.operis_db.orm import session_on
from operis.data_access.operis_db.runs import start_run
from operis.data_access.posong.connection import Scenario
from operis.data_access.tools.past_cases import past_cases

type Get = Callable[[str], Any]

CODE = "CMP-2027-WK"
DAY = date(2027, 1, 27)


@pytest.fixture
def get(session: Session, monkeypatch: pytest.MonkeyPatch) -> Get:
    connection = session.get_bind()
    assert isinstance(connection, Connection)
    with session.begin():
        found = session.scalar(text("select count(*) from experiment.daily_checks"))
    if found:
        pytest.skip("이미 점검한 DB라 알림을 정해 둘 수 없음")

    @contextmanager
    def same_connection(_: Scenario, as_of: datetime | None) -> Iterator[Session]:
        with session_on(connection, as_of) as view:
            yield view

    monkeypatch.setattr(common, "operis_session", same_connection)
    client = TestClient(app, raise_server_exceptions=False)
    return lambda url: client.get(url)


def add_check(session: Session, day: date, status: str, *, alert_sent: bool = False) -> int:
    as_of = datetime(day.year, day.month, day.day, 7, tzinfo=KST) + timedelta(days=1)
    check = DailyCheck(
        experiment_id=1,
        target_date=day,
        run_at=as_of,
        as_of_at=as_of,
        status=status,
        issue_reason="주문 기록이 빠졌습니다." if status == "data_issue" else None,
        streak_days=0,
        alert_sent=alert_sent,
        excluded_dates=[],
        metrics=[
            DailyCheckMetric(
                metric="nonpromo",
                scope=scope,
                a_value=10407.8,
                b_value=12713.4,
                diff=-2305.6,
                ci_low=-3287.0,
                ci_high=-0.4,
            )
            for scope in ("day", "cumulative")
        ],
    )
    with session.begin():
        session.add(check)
        session.flush()
        return check.check_id


def request(day: date = DAY) -> InvestigationRequest:
    return InvestigationRequest(
        experiment_id=1, target_date=day, request_text=None, requested_by=None, conversation_id=None
    )


def start(session: Session) -> int:
    investigation_id = start_investigation(session, request(), job_id=None)
    assert investigation_id is not None
    return investigation_id


def finished(session: Session) -> int:
    investigation_id = start(session)
    for query in QUERIES:
        save_query(
            session,
            investigation_id,
            source=query.source,
            params=query.params,
            selection_reason=query.selection_reason,
            result=query.result,
            duration_ms=1,
        )
    finish_investigation(session, investigation_id, RESULT)
    return investigation_id


def test_alert_carries_the_finished_investigation(session: Session, get: Get) -> None:
    add_check(session, DAY, "alert", alert_sent=True)
    investigation_id = finished(session)

    (alert,) = get("/api/alerts?date=2027-01-28").json()["alerts"]

    assert (alert["kind"], alert["campaign_code"]) == ("cannibalization", CODE)
    assert (alert["period_from"], alert["period_to"]) == ("2027-01-21", "2027-01-27")
    assert alert["as_of"] == "2027-01-28T07:00:00+09:00"
    assert alert["metrics"] == [
        {
            "metric": "nonpromo",
            "a_value": 10408,
            "b_value": 12713,
            "diff": -2306,
            "ci_low": -3287,
            # 반올림하면 0이지만 판정은 반올림하기 전 값으로 한다.
            "ci_high": 0,
            "verdict": "decreased",
        }
    ]
    shown = alert["investigation"]
    assert (shown["state"], shown["investigation_id"]) == ("done", investigation_id)
    assert [each["source"] for each in shown["steps"]] == [each.source for each in QUERIES]
    assert shown["sentences"] == [each.model_dump() for each in RESULT.sentences or []]
    assert shown["suggested_action"] == "keep_watching"


def test_only_alerts_up_to_the_chosen_day_are_shown(session: Session, get: Get) -> None:
    add_check(session, DAY - timedelta(days=1), "watch")
    add_check(session, DAY, "alert", alert_sent=True)
    add_check(session, DAY + timedelta(days=1), "alert")
    assert get("/api/alerts?date=2027-01-27").json() == {"alerts": []}
    (alert,) = get("/api/alerts?date=2027-01-30").json()["alerts"]
    assert alert["target_date"] == "2027-01-27"


def test_data_issue_is_alerted_once_without_investigation(session: Session, get: Get) -> None:
    for back in (2, 1, 0):
        add_check(session, DAY - timedelta(days=back), "data_issue" if back < 2 else "no_signal")
    (alert,) = get("/api/alerts?date=2027-01-28").json()["alerts"]
    assert (alert["target_date"], alert["kind"]) == ("2027-01-26", "data_issue")
    assert (alert["issue_reason"], alert["investigation"]) == ("주문 기록이 빠졌습니다.", None)
    assert [(each["diff"], each["verdict"]) for each in alert["metrics"]] == [(-2306, None)]


def state(get: Get) -> tuple[str, int | None]:
    (alert,) = get("/api/alerts?date=2027-01-28").json()["alerts"]
    shown = alert["investigation"]
    assert shown["state"] == "done" or (shown["sentences"], shown["steps"]) == (None, [])
    return shown["state"], shown["investigation_id"]


def test_state_follows_the_investigation(session: Session, get: Get) -> None:
    add_check(session, DAY, "alert", alert_sent=True)
    assert state(get) == ("failed", None)

    with session.begin():
        # 라이브러리의 트리거는 스키마 없이 이름만 쓴다.
        session.execute(text("set local search_path to experiment"))
        job_id = session.scalar(
            text(
                "insert into procrastinate_jobs (queue_name, task_name, args) values"
                " ('ai', 'investigation', jsonb_build_object("
                "'experiment_id', 1, 'target_date', '2027-01-27')) returning id"
            )
        )
    assert state(get) == ("running", None)

    running = start_investigation(session, request(), job_id=job_id)
    assert running is not None and state(get) == ("running", running)
    finish_investigation(session, running, FAILED)
    assert state(get) == ("failed", running)

    again = finished(session)
    assert state(get) == ("done", again)


def test_investigation_started_by_command_is_running(session: Session, get: Get) -> None:
    add_check(session, DAY, "alert", alert_sent=True)
    investigation_id = start(session)
    # queue를 거치지 않으면 실행을 시작한 시각으로 본다.
    assert state(get)[0] == "failed"
    run_id = start_run(
        session,
        job="investigation",
        as_of=datetime(2027, 1, 28, 7, tzinfo=KST),
        experiment_id=1,
        job_id=None,
        queued_at=None,
        investigation_id=investigation_id,
    )
    assert run_id and state(get) == ("running", investigation_id)


def test_one_investigation(session: Session, get: Get) -> None:
    add_check(session, DAY, "watch")
    investigation_id = finished(session)
    url = f"/api/campaigns/{CODE}/investigations/{investigation_id}"

    shown = get(f"{url}?date=2027-01-28").json()

    assert (shown["state"], shown["stop_reason"]) == ("done", "explained")
    assert shown["open_questions"] == RESULT.open_questions
    assert {each["hypothesis_code"]: each["status"] for each in shown["hypotheses"]} == {
        each.hypothesis_code: each.status for each in RESULT.hypotheses
    }
    assert [each["result"] for each in shown["queries"]] == [
        each.result.model_dump(mode="json") for each in QUERIES
    ]
    hidden = [
        f"{url}?date=2027-01-27",
        f"/api/campaigns/CMP-NONE/investigations/{investigation_id}?date=2027-01-28",
        f"/api/campaigns/{CODE}/investigations/0?date=2027-01-28",
    ]
    for each in hidden:
        response = get(each)
        assert response.status_code == 404
        assert response.json() == {
            "code": "not_found",
            "message": "찾을 수 없습니다.",
            "fields": [],
        }


def test_past_cases_come_with_the_alert(session: Session, get: Get) -> None:
    add_check(session, DAY, "alert", alert_sent=True)
    investigation_id = start(session)
    cases = past_cases("offset", datetime(2027, 1, 28, 7, tzinfo=KST), 1, 1)
    save_query(
        session,
        investigation_id,
        source="past_cases",
        params={},
        selection_reason="비슷한 과거 사례를 찾음",
        result=cases,
        duration_ms=1,
    )
    finish_investigation(session, investigation_id, RESULT)
    (alert,) = get("/api/alerts?date=2027-01-28").json()["alerts"]
    assert cases.rows
    assert alert["investigation"]["past_cases"] == [row.values for row in cases.rows]


@pytest.mark.parametrize(
    "path",
    [f"{CODE}/investigations/{10**20}", "CMP%00/investigations/1", f"{CODE}/investigations/x"],
)
def test_impossible_address_is_not_a_server_error(path: str) -> None:
    response = TestClient(app, raise_server_exceptions=False).get(f"/api/campaigns/{path}")
    assert response.status_code == 422


def test_wrong_values_name_the_field() -> None:
    response = TestClient(app).get("/api/alerts?scenario=none&date=1월28일")
    assert response.status_code == 422
    body = response.json()
    assert body["code"] == "invalid_input"
    assert [each["name"] for each in body["fields"]] == ["scenario", "date"]


def test_server_error_hides_the_details(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*_: object) -> None:
        raise RuntimeError("DB 주소")

    monkeypatch.setattr(common, "operis_session", broken)
    response = TestClient(app, raise_server_exceptions=False).get("/api/alerts")
    assert response.status_code == 500
    assert response.json()["code"] == "server_error" and "DB 주소" not in response.text
