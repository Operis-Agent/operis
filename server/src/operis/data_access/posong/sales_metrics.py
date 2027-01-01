"""행사, 비행사, 전체 상품과 상품별 결제액의 차이. 규칙은 docs/data-dashboard/metrics.md 1, 2절."""

from dataclasses import dataclass
from datetime import date
from itertools import batched
from typing import Literal, get_args

import psycopg

from operis.data_access.metrics import Comparison, GroupSums, compare
from operis.data_access.posong.compared_rows import ComparedRow, compare_amounts
from operis.data_access.posong.experiment_days import EXPERIMENT_DAYS, ExperimentDay, arm_gaps

Metric = Literal["promo", "nonpromo", "total"]
Scope = Literal["day", "cumulative"]

# 마감 시각까지 마감하지 못한 날(is_closed)은 주문이나 환불이 덜 들어온 것이라 빠진 날로 본다.
# 날마다 A, B 순서로 한 줄씩이다. 그룹 칸이 없는 DB에서는 한 줄이 두 그룹의 것이다(view_metrics.py).
_COVERAGE = (
    """
select d.day, d.is_over,
       case when c.status = 'complete' then null else coalesce(c.gap_from, d.starts_at) end,
       case when c.status = 'complete' then null else coalesce(c.gap_to, d.ends_at) end
from """
    + EXPERIMENT_DAYS
    + """
cross join (values ('A'), ('B')) g (arm)
left join experiment.asof_sales_day_coverage s on s.sales_date = d.day
left join experiment.collection_day_coverage c
    on s.is_closed
    and c.experiment_id = d.experiment_id
    and c.coverage_date = d.day
    and c.stream = 'assignment'
    and c.checked_at <= experiment.clock()
    and coalesce(to_jsonb(c) ->> 'arm_code', g.arm) = g.arm
order by 1, g.arm
"""
)

_RECORDS = """
select exists (
           select from experiment.asof_sales_day_coverage
           where sales_date = %(day)s and is_closed
       ),
       coalesce((
           select bool_and(status = 'complete')
           from experiment.collection_day_coverage
           where experiment_id = %(experiment_id)s and coverage_date = %(day)s
             and stream = 'assignment' and checked_at <= experiment.clock()
       ), false)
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

_SPENT = """
select arm_code, customer_id, product_id::text as part, sum(net_amount) as amount
from experiment.assigned_order_items
where experiment_id = %(experiment_id)s
  and sales_date = any(%(dates)s)
  and product_id = any(%(product_ids)s)
group by arm_code, customer_id, product_id
"""

_BUYERS = """
select arm_code, count(distinct customer_id)
from experiment.assigned_order_items
where experiment_id = %(experiment_id)s
  and sales_date = any(%(dates)s)
  and product_id = any(%(product_ids)s)
group by arm_code
"""


@dataclass(frozen=True)
class SalesMetrics:
    """comparisons의 키는 daily_check_metrics의 metric, scope와 같다. 계산할 수 없는 것은 없다."""

    n_a: int
    n_b: int
    excluded_dates: list[date]
    comparisons: dict[tuple[Metric, Scope], Comparison]


def sales_days(conn: psycopg.Connection, experiment_id: int) -> list[ExperimentDay]:
    """실험 기간의 날마다 주문과 배정 기록이 빠진 시간. 승인된 실험이 아니면 빈 목록이다."""
    days: list[ExperimentDay] = []
    rows = conn.execute(_COVERAGE, {"experiment_id": experiment_id}).fetchall()
    for (day, closed, *gap_a), (_, _, *gap_b) in batched(rows, 2, strict=True):
        gaps = arm_gaps(gap_a, gap_b)
        # 한 그룹만 빠져도 그날의 결제액은 두 그룹에서 모두 뺀다.
        days.append(ExperimentDay(day, closed, not gaps, gaps))
    return days


def missing_records(
    conn: psycopg.Connection, experiment_id: int, day: date
) -> list[Literal["orders", "assignments"]]:
    """합계에서 뺀 날(excluded_dates)에 주문과 배정 가운데 무엇이 빠졌는지."""
    row = conn.execute(_RECORDS, {"experiment_id": experiment_id, "day": day}).fetchone()
    assert row is not None
    orders_closed, assignments_complete = row
    if orders_closed:
        return ["assignments"]
    return ["orders"] if assignments_complete else ["orders", "assignments"]


def sales_metrics(conn: psycopg.Connection, experiment_id: int, day: date) -> SalesMetrics:
    """시작일부터 day까지의 지표. conn에는 기준 시각이 설정돼 있어야 한다(read_posong)."""
    days = [d for d in sales_days(conn, experiment_id) if d.day <= day]
    if not days or days[-1].day != day:
        raise ValueError(f"승인된 실험 기간의 날짜가 아닙니다: {day}")
    if not days[-1].closed:
        raise ValueError(f"아직 마감되지 않은 날입니다: {day}")

    counted = [d.day for d in days if d.counted]
    dates_by_scope: dict[Scope, list[date]] = {
        "day": [d for d in counted if d == day],
        "cumulative": counted,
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

    excluded = [d.day for d in days if not d.counted]
    return SalesMetrics(n_a, n_b, excluded, comparisons)


def compare_sales(
    conn: psycopg.Connection,
    experiment_id: int,
    dates: list[date],
    day: date,
    products_by_row: dict[str, list[int]],
) -> dict[str, ComparedRow]:
    """줄마다 묶은 상품의 결제액을 비교한다. dates의 금액을 day까지 배정된 고객 수로 나눈다."""
    return compare_amounts(
        conn,
        _SPENT,
        {"dates": dates, "product_ids": [id for ids in products_by_row.values() for id in ids]},
        experiment_id,
        day,
        {key: [str(id) for id in ids] for key, ids in products_by_row.items()},
    )


def count_buyers(
    conn: psycopg.Connection, experiment_id: int, dates: list[date], product_ids: list[int]
) -> dict[str, int]:
    """상품 가운데 하나라도 산 고객 수. 산 고객이 없는 그룹은 없다."""
    return dict(
        conn.execute(
            _BUYERS,
            {"experiment_id": experiment_id, "dates": dates, "product_ids": product_ids},
        ).fetchall()
    )
