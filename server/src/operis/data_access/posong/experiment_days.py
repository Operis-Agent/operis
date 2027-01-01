"""실험 기간의 날짜. 마감은 asof_sales_day_coverage와 같은 다음 날 오전 6시다."""

from datetime import date
from typing import Any, NamedTuple

import psycopg

from operis.contracts.tool_result import Gap

# SQL의 from 뒤에 붙이면 d가 첫날부터 마지막 날까지 하루에 한 줄이다.
# 승인된 실험이 아니면 줄이 없다.
EXPERIMENT_DAYS = """(
    select v.experiment_id, g::date as day,
           experiment.clock() >= (g::date + 1 + time '06:00') at time zone 'Asia/Seoul' as is_over,
           g::date::timestamp at time zone 'Asia/Seoul' as starts_at,
           (g::date + 1)::timestamp at time zone 'Asia/Seoul' as ends_at
    from experiment.approved_versions v
    cross join generate_series(
        (v.starts_at at time zone 'Asia/Seoul')::date,
        ((v.ends_at - interval '1 microsecond') at time zone 'Asia/Seoul')::date,
        interval '1 day'
    ) g
    where v.experiment_id = %(experiment_id)s
) d
"""

_STARTED_DAYS = (
    "select d.day, d.starts_at <= experiment.clock() from " + EXPERIMENT_DAYS + "order by d.day"
)


class ExperimentDay(NamedTuple):
    day: date
    closed: bool  # 물을 수 있는 날. 결제액과 조회는 마감한 뒤, 나머지는 그날이 시작한 뒤다
    counted: bool  # 그날의 값을 합계에 넣는다
    gaps: list[Gap]


def arm_gaps(gap_a: list[Any], gap_b: list[Any]) -> list[Gap]:
    """A와 B에서 빠진 시간(시작과 끝, 없으면 None). 똑같이 빠졌으면 both 하나로 합친다."""
    same = gap_a == gap_b
    gaps = [Gap(from_=gap_a[0], to=gap_a[1], arm="both" if same else "A")] if gap_a[0] else []
    if gap_b[0] and not same:
        gaps.append(Gap(from_=gap_b[0], to=gap_b[1], arm="B"))
    return gaps


def started_days(conn: psycopg.Connection, experiment_id: int) -> list[ExperimentDay]:
    """실험 기간의 날짜. 바로 기록되는 자료(재고, 행사)는 시작한 날이면 마감 전에도 묻는다."""
    rows = conn.execute(_STARTED_DAYS, {"experiment_id": experiment_id}).fetchall()
    return [ExperimentDay(day, started, True, []) for day, started in rows]
