"""화면에 보일 점검과 그 조사. 무엇을 고르는지는 docs/data-dashboard/daily-check.md 3, 4절.

기준 시각까지의 점검만 읽는다(docs/common/company-db.md 3절). 세션의 기준 시각을 쓴다.
"""

from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal

from sqlalchemy import text
from sqlalchemy.orm import Session

from operis.data_access.metrics import Comparison
from operis.data_access.operis_db.investigation_jobs import INVESTIGATION_TASK

MetricKey = Literal["promo", "nonpromo", "total"]

_CHECKS = """
select c.check_id, c.experiment_id, m.campaign_code, m.name as campaign_name,
       c.target_date, c.as_of_at, c.status, c.issue_reason, c.excluded_dates,
       (v.starts_at at time zone 'Asia/Seoul')::date as starts_on
from experiment.daily_checks c
join experiment.experiments e using (experiment_id)
join marketing.campaigns m using (campaign_id)
join experiment.approved_versions v on v.experiment_id = c.experiment_id
where c.as_of_at <= experiment.clock()
"""

# 집계 문제는 이어지는 동안 시작된 날에만 알린다.
_ALERTS = (
    _CHECKS
    + """
  and (c.alert_sent or (c.status = 'data_issue' and not exists (
      select from experiment.daily_checks b
      where b.experiment_id = c.experiment_id and b.target_date = c.target_date - 1
        and b.status = 'data_issue')))
order by c.target_date desc, c.check_id desc
"""
)

_INVESTIGATED = (
    _CHECKS
    + """
  and c.check_id = (
      select check_id from experiment.investigations
      where investigation_id = :investigation_id and kind = 'investigation')
  and m.campaign_code = :campaign_code
"""
)

_CUMULATIVE = """
select metric, a_value::float8, b_value::float8, diff::float8, ci_low::float8, ci_high::float8
from experiment.daily_check_metrics
where check_id = :check_id and scope = 'cumulative'
"""

# 만든 순서다. 아직 시작하지 않은 작업은 맨 뒤에 온다.
_ATTEMPTS = """
select i.investigation_id, i.job_id, i.stop_reason,
       coalesce(
           (select min(at) from experiment.procrastinate_events
            where job_id = i.job_id and type = 'deferred'),
           (select min(started_at) from experiment.runs
            where investigation_id = i.investigation_id)) as queued_at
from experiment.investigations i
where i.check_id = :check_id and i.kind = 'investigation'
union all
select null, j.id, null,
       (select min(at) from experiment.procrastinate_events
        where job_id = j.id and type = 'deferred')
from experiment.procrastinate_jobs j
where j.task_name = :task_name and j.status in ('todo', 'doing')
  and j.args ->> 'experiment_id' = cast(:experiment_id as text)
  and j.args ->> 'target_date' = cast(:target_date as text)
  and not exists (select from experiment.investigations i where i.job_id = j.id)
order by investigation_id nulls last, job_id
"""


@dataclass(frozen=True)
class CheckView:
    check_id: int
    experiment_id: int
    campaign_code: str
    campaign_name: str
    target_date: date
    as_of_at: datetime
    status: Literal["no_signal", "watch", "alert", "data_issue"]
    issue_reason: str | None
    excluded_dates: list[date]
    starts_on: date


@dataclass(frozen=True)
class SavedAttempt:
    investigation_id: int | None
    job_id: int | None
    stop_reason: str | None
    queued_at: datetime | None


def alert_checks(session: Session) -> list[CheckView]:
    """알림을 띄운 점검. 최근 날부터다."""
    with session.begin():
        return [CheckView(**row) for row in session.execute(text(_ALERTS)).mappings()]


def investigated_check(
    session: Session, campaign_code: str, investigation_id: int
) -> CheckView | None:
    """그 캠페인의 조사가 본 점검. 없거나 기준 시각보다 뒤의 점검이면 None이다."""
    values = {"campaign_code": campaign_code, "investigation_id": investigation_id}
    with session.begin():
        row = session.execute(text(_INVESTIGATED), values).mappings().one_or_none()
        return None if row is None else CheckView(**row)


def cumulative_metrics(session: Session, check_id: int) -> dict[MetricKey, Comparison]:
    """시작일부터 점검한 날까지 쌓은 세 지표. 점검할 때의 값이다."""
    with session.begin():
        rows = session.execute(text(_CUMULATIVE), {"check_id": check_id})
        return {metric: Comparison(*values) for metric, *values in rows}


def check_attempts(session: Session, check: CheckView) -> list[SavedAttempt]:
    """그 점검의 조사와, queue에서 아직 기다리는 작업."""
    values = {
        "check_id": check.check_id,
        "experiment_id": check.experiment_id,
        "target_date": check.target_date,
        "task_name": INVESTIGATION_TASK,
    }
    with session.begin():
        return [SavedAttempt(**row) for row in session.execute(text(_ATTEMPTS), values).mappings()]
