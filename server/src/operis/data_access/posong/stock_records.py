"""옵션(색상과 사이즈)마다의 품절과 남은 수량. 기준 시각에 맞춘 뷰만 읽는다."""

from datetime import date, datetime
from typing import NamedTuple

import psycopg

from operis.data_access.posong.experiment_days import EXPERIMENT_DAYS, ExperimentDay

_DAYS = "select d.day, d.starts_at <= experiment.clock() from " + EXPERIMENT_DAYS + "order by d.day"

_OPTIONS = """
select s.product_id, s.size_code, i.available_quantity
from catalog.skus s
left join experiment.asof_inventories i using (sku_id)
where s.product_id = any(%s)
order by s.product_id, s.size_code
"""

_STOCKOUTS = """
select s.product_id, s.color_code, s.size_code, o.started_at, o.ended_at
from experiment.asof_stockout_periods o
join catalog.skus s using (sku_id)
where s.product_id = any(%(product_ids)s)
  and o.started_at < (%(last)s::date + 1)::timestamp at time zone 'Asia/Seoul'
  and (o.ended_at is null or o.ended_at > %(first)s::date::timestamp at time zone 'Asia/Seoul')
order by o.started_at, s.color_code, s.size_code
"""


class Option(NamedTuple):
    product_id: int
    size: str
    quantity: int | None  # None이면 재고 기록이 없다


class Stockout(NamedTuple):
    product_id: int
    color: str
    size: str
    started_at: datetime
    ended_at: datetime | None  # None이면 기준 시각에 아직 품절이다


def stock_days(conn: psycopg.Connection, experiment_id: int) -> list[ExperimentDay]:
    """실험 기간의 날짜. 재고는 바로 기록되므로 마감을 기다리지 않고 시작한 날까지 본다."""
    rows = conn.execute(_DAYS, {"experiment_id": experiment_id}).fetchall()
    return [ExperimentDay(day, started, True, []) for day, started in rows]


def stock_options(conn: psycopg.Connection, product_ids: list[int]) -> list[Option]:
    return [Option(*row) for row in conn.execute(_OPTIONS, [product_ids]).fetchall()]


def stockouts_between(
    conn: psycopg.Connection, product_ids: list[int], first: date, last: date
) -> list[Stockout]:
    """first부터 last까지와 조금이라도 겹친 품절."""
    params = {"product_ids": product_ids, "first": first, "last": last}
    return [Stockout(*row) for row in conn.execute(_STOCKOUTS, params).fetchall()]
