"""매일 점검을 읽고 저장한다. 설계는 docs/data-dashboard/daily-check.md 5, 6절."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

import psycopg

from operis.data_access.metrics import Comparison
from operis.data_access.posong.experiment_days import EXPERIMENT_DAYS
from operis.data_access.posong.sales_metrics import Metric, Scope

# 점검은 다음 날 오전 7시의 값으로 한다. 늦게 돌려도 제때 돌렸을 때와 같아야 한다.
# 바뀐 날은 점검할 날이 아니라 지금까지의 기록으로 본다. 늦게 적은 변경도 멈추게 하려는 것이다.
_DAYS_TO_CHECK = (
    """
select d.day, (d.day + 1 + time '07:00') at time zone 'Asia/Seoul'
from """
    + EXPERIMENT_DAYS
    + """
where (d.day + 1 + time '07:00') at time zone 'Asia/Seoul' <= experiment.clock()
  and d.day > coalesce(
      (select max(target_date) from experiment.daily_checks
       where experiment_id = %(experiment_id)s), '-infinity')
  and d.day < coalesce(
      (select min((t.changed_at at time zone 'Asia/Seoul')::date)
       from experiment.decision_timeline t
       join experiment.experiments e using (experiment_code)
       where e.experiment_id = %(experiment_id)s and t.stops_monitoring), 'infinity')
order by d.day
"""
)

_LAST_STREAK = """
select c.streak_days, c.signal_started_on,
       exists (
           select from experiment.daily_checks s
           where s.experiment_id = c.experiment_id
             and s.signal_started_on = c.signal_started_on
             and s.alert_sent
       )
from experiment.daily_checks c
where c.experiment_id = %s
order by c.target_date desc
limit 1
"""

_INSERT_CHECK = """
insert into experiment.daily_checks
    (experiment_id, target_date, run_at, as_of_at, status, overall_decline, issue_reason,
     n_a, n_b, streak_days, signal_started_on, alert_sent, excluded_dates)
values
    (%(experiment_id)s, %(target_date)s, %(run_at)s, %(as_of_at)s, %(status)s,
     %(overall_decline)s, %(issue_reason)s, %(n_a)s, %(n_b)s, %(streak_days)s,
     %(signal_started_on)s, %(alert_sent)s, %(excluded_dates)s)
returning check_id
"""

_INSERT_METRIC = """
insert into experiment.daily_check_metrics
    (check_id, metric, scope, a_value, b_value, diff, ci_low, ci_high, p_value)
values (%s, %s, %s, %s, %s, %s, %s, %s, %s)
"""


@dataclass(frozen=True)
class ApprovedRule:
    experiment_id: int
    allocation_a_bps: int
    ratio_p_threshold: float
    alert_streak_days: int


def approved_rules(conn: psycopg.Connection) -> list[ApprovedRule]:
    """기준 시각에 승인돼 있는 실험과 승인할 때 정한 점검 기준."""
    rows = conn.execute("""
        select experiment_id, allocation_a_bps, (srm_rule ->> 'p_threshold')::float8,
               alert_streak_days
        from experiment.approved_versions
        order by experiment_id
    """).fetchall()
    return [ApprovedRule(*row) for row in rows]


def days_to_check(conn: psycopg.Connection, experiment_id: int) -> list[tuple[date, datetime]]:
    """아직 점검하지 않은 날과 그날을 볼 기준 시각. 오래된 날부터다."""
    return conn.execute(_DAYS_TO_CHECK, {"experiment_id": experiment_id}).fetchall()


def last_streak(conn: psycopg.Connection, experiment_id: int) -> tuple[int, date | None, bool]:
    """마지막 점검의 이어진 날수, 신호가 시작된 날, 그 신호로 이미 알렸는지."""
    return conn.execute(_LAST_STREAK, [experiment_id]).fetchone() or (0, None, False)


def save_check(
    conn: psycopg.Connection,
    check: Mapping[str, Any],
    comparisons: Mapping[tuple[Metric, Scope], Comparison],
) -> int:
    """점검 한 줄과 지표를 함께 저장한다. 하나라도 실패하면 아무것도 남지 않는다."""
    with conn.transaction(), conn.cursor() as cur:
        row = cur.execute(_INSERT_CHECK, check).fetchone()
        assert row is not None
        cur.executemany(
            _INSERT_METRIC,
            [
                (
                    row[0],
                    metric,
                    scope,
                    c.a_value,
                    c.b_value,
                    c.diff,
                    c.ci_low,
                    c.ci_high,
                    c.p_value,
                )
                for (metric, scope), c in comparisons.items()
            ],
        )
        return row[0]
