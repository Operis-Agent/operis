"""행사, 비행사, 전체 상품의 하루 차이와 쌓인 차이. 규칙은 docs/data-dashboard/metrics.md 1, 2절."""

from dataclasses import dataclass
from datetime import date
from typing import Literal, get_args

import psycopg

from operis.data_access.metrics import Comparison, GroupSums, compare

Metric = Literal["promo", "nonpromo", "total"]
Scope = Literal["day", "cumulative"]

# 시작일부터 물은 날까지 하루에 한 줄. 마감은 asof_sales_day_coverage와 같은 다음 날 오전 6시다.
# 그때까지 마감하지 못한 날(is_closed)은 주문이나 환불이 덜 들어온 것이라 빠진 날로 본다.
_COVERAGE = """
select d::date,
       coalesce(s.is_closed and c.status = 'complete', false),
       experiment.clock() >= (d::date + 1 + time '06:00') at time zone 'Asia/Seoul'
from experiment.approved_versions v
cross join generate_series(
    (v.starts_at at time zone 'Asia/Seoul')::date,
    least(%(day)s, ((v.ends_at - interval '1 microsecond') at time zone 'Asia/Seoul')::date),
    interval '1 day'
) d
left join experiment.asof_sales_day_coverage s on s.sales_date = d::date
left join experiment.collection_day_coverage c
    on c.experiment_id = v.experiment_id
    and c.coverage_date = d::date
    and c.stream = 'assignment'
    and c.checked_at <= experiment.clock()
where v.experiment_id = %(experiment_id)s
order by 1
"""

# 고객마다 먼저 더한 뒤 제곱한다. 사지 않은 고객은 0원으로 들어간다.
# net_amount는 부를 때마다 환불을 다시 찾으므로, 전체는 따로 더하지 않고 두 합을 더한다.
_GROUP_SUMS = """
with spent as (
    select customer_id,
           sum(net_amount) filter (where is_promo) as promo,
           sum(net_amount) filter (where not is_promo) as nonpromo
    from experiment.assigned_order_items
    where experiment_id = %(experiment_id)s and sales_date = any(%(dates)s)
    group by customer_id
)
select m.metric, a.arm_code, count(*), sum(m.amount), sum(m.amount * m.amount)
from experiment.assignments a
left join spent s using (customer_id)
cross join lateral (values
    ('promo', coalesce(s.promo, 0)),
    ('nonpromo', coalesce(s.nonpromo, 0)),
    ('total', coalesce(s.promo, 0) + coalesce(s.nonpromo, 0))
) m (metric, amount)
where a.experiment_id = %(experiment_id)s
  and a.assigned_at < (%(day)s + 1)::timestamp at time zone 'Asia/Seoul'
group by m.metric, a.arm_code
"""


@dataclass(frozen=True)
class SalesMetrics:
    """comparisons의 키는 daily_check_metrics의 metric, scope와 같다. 계산할 수 없는 것은 없다."""

    n_a: int
    n_b: int
    excluded_dates: list[date]
    comparisons: dict[tuple[Metric, Scope], Comparison]


def sales_metrics(conn: psycopg.Connection, experiment_id: int, day: date) -> SalesMetrics:
    """시작일부터 day까지의 지표. conn에는 기준 시각이 설정돼 있어야 한다(read_posong)."""
    coverage = conn.execute(_COVERAGE, {"experiment_id": experiment_id, "day": day}).fetchall()
    if not coverage or coverage[-1][0] != day:
        raise ValueError(f"승인된 실험 기간의 날짜가 아닙니다: {day}")
    if not coverage[-1][2]:
        raise ValueError(f"아직 마감되지 않은 날입니다: {day}")

    usable = [d for d, complete, _ in coverage if complete]
    dates_by_scope: dict[Scope, list[date]] = {
        "day": [d for d in usable if d == day],
        "cumulative": usable,
    }
    n_a = n_b = 0
    empty = GroupSums(0, 0, 0)
    comparisons: dict[tuple[Metric, Scope], Comparison] = {}
    for scope, dates in dates_by_scope.items():
        rows = conn.execute(
            _GROUP_SUMS, {"experiment_id": experiment_id, "day": day, "dates": dates}
        ).fetchall()
        sums = {(metric, arm): GroupSums(n, s1, s2) for metric, arm, n, s1, s2 in rows}
        for metric in get_args(Metric):
            a, b = sums.get((metric, "A"), empty), sums.get((metric, "B"), empty)
            n_a, n_b = a.n, b.n
            result = compare(a, b)
            # 볼 날이 모두 빠졌으면 0원이 아니라 모르는 값이다.
            if dates and result is not None:
                comparisons[metric, scope] = result

    excluded = [d for d, complete, _ in coverage if not complete]
    return SalesMetrics(n_a, n_b, excluded, comparisons)
