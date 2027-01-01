"""유입 경로와 상품별 상세 조회 수의 차이. 규칙은 docs/data-dashboard/metrics.md 5절."""

from collections.abc import Sequence
from datetime import date
from itertools import batched
from typing import NamedTuple

import psycopg

from operis.contracts.tool_result import EntryPath, Gap
from operis.data_access.posong.compared_rows import ComparedRow, compare_amounts

# 실험의 첫날부터 마지막 날까지 날마다 A, B 순서로 한 줄씩. 마감은 결제액과 같은 다음 날 오전 6시다.
# 빠진 시각을 모르거나 수집을 확인한 기록이 없으면(known이 false) 하루가 모두 빠진 것으로 본다.
# 수집 기록에 그룹 칸(arm_code)이 아직 없는 DB에서는 한 줄이 두 그룹의 것이다
# (docs/infra-api/operis-database.md 3-1절).
_DAYS = """
select d::date,
       experiment.clock() >= (d::date + 1 + time '06:00') at time zone 'Asia/Seoul',
       coalesce(c.status = 'complete' or c.gap_from is not null, false) as known,
       case when c.status = 'complete' then null
            else coalesce(c.gap_from, d::date::timestamp at time zone 'Asia/Seoul') end,
       case when c.status = 'complete' then null
            else coalesce(c.gap_to, (d::date + 1)::timestamp at time zone 'Asia/Seoul') end
from experiment.approved_versions v
cross join generate_series(
    (v.starts_at at time zone 'Asia/Seoul')::date,
    ((v.ends_at - interval '1 microsecond') at time zone 'Asia/Seoul')::date,
    interval '1 day'
) d
cross join (values ('A'), ('B')) g (arm)
left join experiment.collection_day_coverage c
    on c.experiment_id = v.experiment_id
    and c.coverage_date = d::date
    and c.stream = 'event'
    and c.checked_at <= experiment.clock()
    and coalesce(to_jsonb(c) ->> 'arm_code', g.arm) = g.arm
where v.experiment_id = %s
order by 1, g.arm
"""

_VIEWS = """
select a.arm_code, e.customer_id, e.entry_path || '/' || e.product_id as part, count(*) as amount
from experiment.customer_events e
join experiment.assignments a using (experiment_id, customer_id)
where e.experiment_id = %(experiment_id)s
  and e.event_type = 'product_view'
  and e.product_id = any(%(product_ids)s)
  and e.occurred_at >= a.assigned_at
  and (e.occurred_at at time zone 'Asia/Seoul')::date = any(%(dates)s)
group by a.arm_code, e.customer_id, e.entry_path, e.product_id
"""


# 줄에 합칠 유입 경로와 상품
Views = tuple[Sequence[EntryPath], Sequence[int]]


class ViewDay(NamedTuple):
    day: date
    closed: bool  # 마감 시각이 지났다
    counted: bool  # 그날의 조회를 합계에 넣는다
    gaps: list[Gap]


def view_days(conn: psycopg.Connection, experiment_id: int) -> list[ViewDay]:
    """실험 기간의 날마다 행동 기록이 빠진 시간. 승인된 실험이 아니면 빈 목록이다."""
    days: list[ViewDay] = []
    rows = conn.execute(_DAYS, [experiment_id]).fetchall()
    for (day, closed, known, *gap_a), (_, _, _, *gap_b) in batched(rows, 2, strict=True):
        # 두 그룹이 똑같이 빠졌으면 남은 기록을 넣는다. 다르면 빠진 쪽만 덜 본 것처럼 보인다.
        same = gap_a == gap_b
        gaps = [Gap(from_=gap_a[0], to=gap_a[1], arm="both" if same else "A")] if gap_a[0] else []
        if gap_b[0] and not same:
            gaps.append(Gap(from_=gap_b[0], to=gap_b[1], arm="B"))
        days.append(ViewDay(day, closed, same and known, gaps))
    return days


def compare_views(
    conn: psycopg.Connection,
    experiment_id: int,
    dates: list[date],
    day: date,
    rows: dict[str, Views],
) -> dict[str, ComparedRow]:
    """줄마다 정한 유입 경로와 상품의 조회 수를 비교한다. 나누는 수는 day까지 배정된 고객 수다."""
    return compare_amounts(
        conn,
        _VIEWS,
        {"dates": dates, "product_ids": [id for _, ids in rows.values() for id in ids]},
        experiment_id,
        day,
        {
            key: [f"{path}/{id}" for path in paths for id in ids]
            for key, (paths, ids) in rows.items()
        },
    )
