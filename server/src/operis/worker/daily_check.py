"""매일 점검. 순서는 docs/data-dashboard/daily-check.md 1, 5절.

밀린 날까지 점검하고, 신호가 있는 날의 조사를 AI queue에 넣는다.
  python -m operis.worker.daily_check offset
점검만 저장하고 조사는 넣지 않는다. 연습 문제를 풀 때만 쓴다.
  python -m operis.worker.daily_check offset --checks-only
"""

import sys
from collections.abc import Callable, Iterator
from dataclasses import asdict, dataclass
from datetime import date, datetime

import psycopg
from procrastinate import App
from sqlalchemy.orm import Session

from operis.contracts.investigation_request import InvestigationRequest
from operis.data_access.operis_db.daily_checks import (
    ApprovedRule,
    DailyCheck,
    DailyCheckMetric,
    approved_rules,
    days_to_check,
    last_checks_without_investigation,
    last_streak,
)
from operis.data_access.operis_db.investigation_jobs import enqueue_investigation
from operis.data_access.operis_db.orm import operis_session
from operis.data_access.operis_db.queue import queue_app
from operis.data_access.posong.connection import Scenario, read_posong
from operis.data_access.posong.sales_metrics import SalesMetrics, missing_records, sales_metrics
from operis.rules.daily_check import (
    CheckResult,
    CheckRule,
    DayFacts,
    MissingRecord,
    Streak,
    judge_day,
    needs_investigation,
)


@dataclass(frozen=True)
class SavedCheck:
    check_id: int
    experiment_id: int
    target_date: date
    result: CheckResult


def check_and_enqueue(scenario: Scenario, now: datetime | None = None) -> Iterator[SavedCheck]:
    """run_daily_checks처럼 점검하고, 하루를 저장할 때마다 그날의 조사를 넣는다.

    그날의 조사를 넣지 못하면 그 실험은 거기서 멈춘다. 다시 돌리면 마지막 점검의 조사부터 넣는다.
    그것도 넣지 못하면 점검은 계속한다. queue가 고장 나도 아침마다 그날의 알림은 나가야 한다.
    여러 날이 밀렸으면 한 번에 다음 신호가 있는 날까지만 간다. 더 가면 그사이의 조사를 모두 잃는다.
    """
    errors: list[Exception] = []
    with queue_app(scenario).open() as app:
        with operis_session(scenario, now) as session, session.begin():
            left = [
                (check.experiment_id, check.target_date, check.status)
                for check in last_checks_without_investigation(session)
            ]
        for experiment_id, day, status in left:
            try:
                _enqueue(app, experiment_id, day, status)
            except Exception as error:
                error.add_note(f"{scenario}의 실험 {experiment_id}, {day}의 조사를 넣지 못함")
                errors.append(error)

        def enqueue(check: SavedCheck) -> None:
            _enqueue(app, check.experiment_id, check.target_date, check.result.status)

        try:
            yield from run_daily_checks(scenario, now, after_save=enqueue)
        except ExceptionGroup as group:
            errors.extend(group.exceptions)
    if errors:
        raise ExceptionGroup("점검하거나 조사를 넣는 일을 끝내지 못했습니다.", errors)


def _enqueue(app: App, experiment_id: int, day: date, status: str) -> None:
    if not needs_investigation(status):
        return
    request = InvestigationRequest(
        experiment_id=experiment_id,
        target_date=day,
        request_text=None,
        requested_by=None,
        conversation_id=None,
    )
    enqueue_investigation(app, request)


def run_daily_checks(
    scenario: Scenario,
    now: datetime | None = None,
    after_save: Callable[[SavedCheck], None] | None = None,
) -> Iterator[SavedCheck]:
    """밀린 날까지 점검해 하루를 저장할 때마다 내준다. now가 없으면 DB의 시연 시계를 쓴다.

    끝까지 꺼내야 모두 점검한다. 뒤의 날이 실패해도 앞서 저장한 점검은 이미 받은 것이다.

    한 날이 실패하면 그 실험은 거기서 멈춘다. 앞 날이 빠지면 이어진 날수가 틀리기 때문이다.
    다른 실험은 계속하고, 실패는 끝에서 모아 알린다.
    """
    errors: list[Exception] = []
    with operis_session(scenario, now) as session:
        with session.begin():
            # 점검할 날은 미리 써 둔 SQL로 찾으므로 session이 쓰는 psycopg 연결을 꺼낸다.
            conn = session.connection().connection.driver_connection
            assert isinstance(conn, psycopg.Connection)
            row = conn.execute("select experiment.clock()").fetchone()
            assert row is not None
            run_at: datetime = row[0]
            todo = [
                (rule, days_to_check(conn, rule.experiment_id)) for rule in approved_rules(conn)
            ]
        for rule, days in todo:
            try:
                for day, as_of in days:
                    check = _check_day(session, scenario, rule, day, as_of, run_at)
                    yield check
                    if after_save is not None:
                        after_save(check)
            except Exception as error:
                error.add_note(f"{scenario}의 실험 {rule.experiment_id} 점검이 멈춤")
                errors.append(error)
    if errors:
        raise ExceptionGroup("매일 점검을 끝내지 못했습니다.", errors)


def _check_day(
    session: Session,
    scenario: Scenario,
    approved: ApprovedRule,
    day: date,
    as_of: datetime,
    run_at: datetime,
) -> SavedCheck:
    experiment_id = approved.experiment_id
    with read_posong(scenario, as_of) as reader:
        metrics = sales_metrics(reader, experiment_id, day)
        excluded = day in metrics.excluded_dates
        missing = missing_records(reader, experiment_id, day) if excluded else []

    rule = CheckRule(
        approved.allocation_a_bps, approved.ratio_p_threshold, approved.alert_streak_days
    )
    # 점검과 지표를 함께 저장한다. 하나라도 실패하면 그날은 아무것도 남지 않는다.
    with session.begin():
        before = Streak(*last_streak(session, experiment_id))
        result = judge_day(_facts(day, missing, metrics), before, rule)
        check = DailyCheck(
            **asdict(result),
            experiment_id=experiment_id,
            target_date=day,
            run_at=run_at,
            as_of_at=as_of,
            n_a=metrics.n_a,
            n_b=metrics.n_b,
            excluded_dates=metrics.excluded_dates,
            metrics=[
                DailyCheckMetric(metric=metric, scope=scope, **asdict(comparison))
                for (metric, scope), comparison in metrics.comparisons.items()
            ],
        )
        session.add(check)
        session.flush()
        return SavedCheck(check.check_id, experiment_id, day, result)


def _facts(day: date, missing: list[MissingRecord], metrics: SalesMetrics) -> DayFacts:
    found = metrics.comparisons
    promo, nonpromo = found.get(("promo", "day")), found.get(("nonpromo", "day"))
    stacked_nonpromo = found.get(("nonpromo", "cumulative"))
    stacked_total = found.get(("total", "cumulative"))
    return DayFacts(
        day=day,
        missing=missing,
        n_a=metrics.n_a,
        n_b=metrics.n_b,
        promo_diff=promo and promo.diff,
        nonpromo_diff=nonpromo and nonpromo.diff,
        nonpromo_verdict=stacked_nonpromo and stacked_nonpromo.verdict,
        total_verdict=stacked_total and stacked_total.verdict,
    )


def main() -> None:
    match sys.argv[1:]:
        case [scenario]:
            run = check_and_enqueue
        case [scenario, "--checks-only"]:
            run = run_daily_checks
        case _:
            sys.exit("사용법: python -m operis.worker.daily_check 상황(예: offset) [--checks-only]")
    for check in run(scenario):  # type: ignore[arg-type]
        alert = " 알림" if check.result.alert_sent else ""
        print(f"{check.target_date} {check.result.status}{alert}")


if __name__ == "__main__":
    main()
