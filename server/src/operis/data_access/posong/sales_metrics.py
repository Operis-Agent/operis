"""행사, 비행사, 전체 상품과 상품별 결제액의 차이. 규칙은 docs/data-dashboard/metrics.md 1, 2절."""

from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal, NamedTuple, get_args

import psycopg

from operis.data_access.metrics import Comparison, GroupSums, compare

Metric = Literal["promo", "nonpromo", "total"]
Scope = Literal["day", "cumulative"]

# 실험의 첫날부터 마지막 날까지 하루에 한 줄.
# 마감은 asof_sales_day_coverage와 같은 다음 날 오전 6시다.
# 그때까지 마감하지 못한 날(is_closed)은 주문이나 환불이 덜 들어온 것이라 빠진 날로 본다.
_COVERAGE = """
select d::date,
       coalesce(s.is_closed and c.status = 'complete', false),
       experiment.clock() >= (d::date + 1 + time '06:00') at time zone 'Asia/Seoul',
       coalesce(case when s.is_closed then c.gap_from end,
                d::date::timestamp at time zone 'Asia/Seoul'),
       coalesce(case when s.is_closed then c.gap_to end,
                (d::date + 1)::timestamp at time zone 'Asia/Seoul')
from experiment.approved_versions v
cross join generate_series(
    (v.starts_at at time zone 'Asia/Seoul')::date,
    ((v.ends_at - interval '1 microsecond') at time zone 'Asia/Seoul')::date,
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

# 줄마다 정한 상품 묶음을 고객별로 먼저 더한다. 한 고객이 여러 상품을 사도 합계 줄에서는 한 명이다.
_ROW_SUMS = """
with spent as materialized (
    select arm_code, customer_id, product_id, sum(net_amount) as amount
    from experiment.assigned_order_items
    where experiment_id = %(experiment_id)s
      and sales_date = any(%(dates)s)
      and product_id = any(%(product_ids)s)
    group by arm_code, customer_id, product_id
), row_spent as (
    select r.row_key, s.arm_code, s.customer_id, sum(s.amount) as amount
    from unnest(%(row_keys)s::text[], %(product_ids)s::bigint[]) r (row_key, product_id)
    join spent s using (product_id)
    group by r.row_key, s.arm_code, s.customer_id
), assigned as (
    select arm_code, count(*) as n
    from experiment.assignments
    where experiment_id = %(experiment_id)s
      and assigned_at < (%(day)s + 1)::timestamp at time zone 'Asia/Seoul'
    group by arm_code
)
select k.row_key, a.arm_code, a.n, count(r.customer_id),
       coalesce(sum(r.amount), 0), coalesce(sum(r.amount * r.amount), 0)
from (select distinct unnest(%(row_keys)s::text[]) as row_key) k
cross join assigned a
left join row_spent r on r.row_key = k.row_key and r.arm_code = a.arm_code
group by k.row_key, a.arm_code, a.n
"""

_BUYERS = """
select arm_code, count(distinct customer_id)
from experiment.assigned_order_items
where experiment_id = %(experiment_id)s
  and sales_date = any(%(dates)s)
  and product_id = any(%(product_ids)s)
group by arm_code
"""


class SalesDay(NamedTuple):
    day: date
    usable: bool  # 주문과 배정 기록이 모두 있다
    closed: bool  # 마감 시각이 지났다
    gap_from: datetime  # gap_from과 gap_to는 usable이 아닌 날에만 본다
    gap_to: datetime


@dataclass(frozen=True)
class RowSales:
    comparison: Comparison
    buyers: dict[str, int]  # 그룹마다 산 고객 수. 모두 환불한 고객도 센다.


@dataclass(frozen=True)
class SalesMetrics:
    """comparisons의 키는 daily_check_metrics의 metric, scope와 같다. 계산할 수 없는 것은 없다."""

    n_a: int
    n_b: int
    excluded_dates: list[date]
    comparisons: dict[tuple[Metric, Scope], Comparison]


def sales_days(conn: psycopg.Connection, experiment_id: int) -> list[SalesDay]:
    """실험 기간의 날마다 결제액을 셀 수 있는지. 승인된 실험이 아니면 빈 목록이다."""
    rows = conn.execute(_COVERAGE, {"experiment_id": experiment_id}).fetchall()
    return [SalesDay(*row) for row in rows]


def sales_metrics(conn: psycopg.Connection, experiment_id: int, day: date) -> SalesMetrics:
    """시작일부터 day까지의 지표. conn에는 기준 시각이 설정돼 있어야 한다(read_posong)."""
    days = [d for d in sales_days(conn, experiment_id) if d.day <= day]
    if not days or days[-1].day != day:
        raise ValueError(f"승인된 실험 기간의 날짜가 아닙니다: {day}")
    if not days[-1].closed:
        raise ValueError(f"아직 마감되지 않은 날입니다: {day}")

    usable = [d.day for d in days if d.usable]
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

    excluded = [d.day for d in days if not d.usable]
    return SalesMetrics(n_a, n_b, excluded, comparisons)


def compare_rows(
    conn: psycopg.Connection,
    experiment_id: int,
    dates: list[date],
    day: date,
    products_by_row: dict[str, list[int]],
) -> dict[str, RowSales]:
    """줄마다 묶은 상품의 결제액을 비교한다. dates의 금액을 day까지 배정된 고객 수로 나눈다."""
    pairs = [(key, product) for key, products in products_by_row.items() for product in products]
    rows = conn.execute(
        _ROW_SUMS,
        {
            "experiment_id": experiment_id,
            "dates": dates,
            "day": day,
            "row_keys": [key for key, _ in pairs],
            "product_ids": [product for _, product in pairs],
        },
    ).fetchall()
    sums = {(key, arm): GroupSums(n, s1, s2) for key, arm, n, _, s1, s2 in rows}
    buyers = {(key, arm): count for key, arm, _, count, _, _ in rows}
    empty = GroupSums(0, 0, 0)
    result: dict[str, RowSales] = {}
    for key in products_by_row:
        comparison = compare(sums.get((key, "A"), empty), sums.get((key, "B"), empty))
        if comparison is None:
            raise ValueError(f"고객이 배정되지 않은 그룹이 있습니다: {day}")
        result[key] = RowSales(comparison, {arm: buyers[key, arm] for arm in ("A", "B")})
    return result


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
