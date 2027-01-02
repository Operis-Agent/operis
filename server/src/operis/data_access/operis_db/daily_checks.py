"""매일 점검의 테이블과 점검할 날. 설계는 docs/data-dashboard/daily-check.md 5, 6절."""

from dataclasses import dataclass
from datetime import date, datetime

import psycopg
from sqlalchemy import ARRAY, Date, ForeignKey, exists, func, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.orm import Mapped, Session, mapped_column, relationship

from operis.data_access.operis_db.investigations import InvestigationRow
from operis.data_access.operis_db.orm import Base
from operis.data_access.posong.experiment_days import EXPERIMENT_DAYS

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


class DailyCheck(Base):
    """실험의 하루 점검. 저장한 뒤에는 DB가 고치거나 지우지 못하게 막는다."""

    __tablename__ = "daily_checks"

    check_id: Mapped[int] = mapped_column(primary_key=True)
    experiment_id: Mapped[int]
    target_date: Mapped[date]
    run_at: Mapped[datetime]
    as_of_at: Mapped[datetime]
    status: Mapped[str]
    overall_decline: Mapped[bool | None]
    issue_reason: Mapped[str | None]
    n_a: Mapped[int | None]
    n_b: Mapped[int | None]
    streak_days: Mapped[int]
    signal_started_on: Mapped[date | None]
    alert_sent: Mapped[bool]
    excluded_dates: Mapped[list[date]] = mapped_column(ARRAY(Date))

    metrics: Mapped[list["DailyCheckMetric"]] = relationship()


class DailyCheckMetric(Base):
    """점검 하나의 지표 하나. 구간을 계산할 수 없으면 ci_low, ci_high, p_value가 None이다."""

    __tablename__ = "daily_check_metrics"

    check_id: Mapped[int] = mapped_column(ForeignKey(DailyCheck.check_id), primary_key=True)
    metric: Mapped[str] = mapped_column(primary_key=True)
    scope: Mapped[str] = mapped_column(primary_key=True)
    a_value: Mapped[float]
    b_value: Mapped[float]
    diff: Mapped[float]
    ci_low: Mapped[float | None]
    ci_high: Mapped[float | None]
    p_value: Mapped[float | None]


@dataclass(frozen=True)
class ApprovedRule:
    experiment_id: int
    allocation_a_bps: int
    ratio_p_threshold: float
    alert_streak_days: int
    required_n_per_group: int | None  # 계산하지 못했으면 None
    min_lift_amount: int


def approved_rules(conn: psycopg.Connection) -> list[ApprovedRule]:
    """기준 시각에 승인돼 있는 실험과 승인할 때 정한 점검과 권장의 기준."""
    rows = conn.execute("""
        select experiment_id, allocation_a_bps, (srm_rule ->> 'p_threshold')::float8,
               alert_streak_days, required_n_per_group, min_lift_amount
        from experiment.approved_versions
        order by experiment_id
    """).fetchall()
    return [ApprovedRule(*row) for row in rows]


def days_to_check(conn: psycopg.Connection, experiment_id: int) -> list[tuple[date, datetime]]:
    """아직 점검하지 않은 날과 그날을 볼 기준 시각. 오래된 날부터다."""
    return conn.execute(_DAYS_TO_CHECK, {"experiment_id": experiment_id}).fetchall()


def last_streak(session: Session, experiment_id: int) -> tuple[int, date | None, bool]:
    """마지막 점검의 이어진 날수, 신호가 시작된 날, 그 신호로 이미 알렸는지."""
    checks = select(DailyCheck).where(DailyCheck.experiment_id == experiment_id)
    last = session.scalars(checks.order_by(DailyCheck.target_date.desc()).limit(1)).first()
    if last is None:
        return 0, None, False
    alerted = checks.where(
        DailyCheck.signal_started_on == last.signal_started_on, DailyCheck.alert_sent
    )
    return last.streak_days, last.signal_started_on, session.scalars(alerted).first() is not None


def last_checks_without_investigation(session: Session) -> list[DailyCheck]:
    """실험마다 기준 시각까지의 마지막 점검 가운데 조사를 시작한 적이 없는 것."""
    last = (
        select(DailyCheck.check_id)
        .where(DailyCheck.as_of_at <= func.experiment.clock())
        .ext(distinct_on(DailyCheck.experiment_id))
        .order_by(DailyCheck.experiment_id, DailyCheck.target_date.desc())
    )
    investigated = exists().where(
        InvestigationRow.check_id == DailyCheck.check_id, InvestigationRow.kind == "investigation"
    )
    checks = select(DailyCheck).where(DailyCheck.check_id.in_(last), ~investigated)
    return list(session.scalars(checks.order_by(DailyCheck.experiment_id)))
