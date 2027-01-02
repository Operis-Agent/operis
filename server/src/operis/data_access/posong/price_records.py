"""상품의 할인 전 가격과 할인율이 바뀐 때. 할인율은 만분율이라 15%가 1500이다."""

from datetime import date, datetime, time, timedelta
from typing import NamedTuple

import psycopg

from operis.contracts.tool_result import KST

_PRICE_CHANGES = """
select s.product_id, s.color_code, s.size_code, c.valid_from, c.before, c.unit_price
from (
    select sku_id, valid_from, unit_price,
           lag(unit_price) over (partition by sku_id order by valid_from) as before
    from catalog.sku_prices
) c
join catalog.skus s using (sku_id)
where s.product_id = any(%(product_ids)s)
  and c.before <> c.unit_price
  and c.valid_from <= experiment.clock()
  and c.valid_from >= %(since)s and c.valid_from < %(until)s
order by c.valid_from, c.before, c.unit_price, s.color_code, s.size_code
"""

_UNIT_PRICES = """
select s.product_id, min(c.unit_price)
from catalog.sku_prices c
join catalog.skus s using (sku_id)
where s.product_id = any(%s)
  and c.valid_from <= experiment.clock()
  and (c.valid_to is null or c.valid_to > experiment.clock())
group by s.product_id
"""

# 행사를 멈춰도 promotion_terms의 끝 시각은 그대로라, 행사가 열려 있던 때와 만나는 동안만 할인이다.
_DISCOUNTS = """
select * from (
    select x.product_id,
           greatest(t.valid_from, x.valid_from, s.valid_from) as starts_at,
           least(t.valid_to, x.valid_to, s.valid_to) as ends_at,
           case t.discount_type when 'percent' then t.discount_value end
    from marketing.promotion_terms t
    join marketing.promotion_products x using (promotion_product_id)
    join marketing.promotion_status_periods s on s.promotion_id = x.promotion_id
    where x.product_id = any(%(product_ids)s)
      and s.status = 'active'
      and t.discount_type <> 'none'
) d
where starts_at < ends_at
  and starts_at <= experiment.clock()
  and ends_at >= %(since)s
"""

_PLAN = """
select v.starts_at, m.starts_at, m.ends_at, experiment.clock()
from experiment.approved_versions v
join experiment.experiments e on e.experiment_id = v.experiment_id
left join marketing.promotions m on m.promotion_id = e.promotion_id
where v.experiment_id = %s
"""

_APPROVED = """
select x.product_id, x.discount_bps
from experiment.experiment_products x
join experiment.approved_versions v on v.version_id = x.version_id
where v.experiment_id = %s and x.role = 'promo'
"""


_WITHOUT_START_PRICE = """
select count(*)
from experiment.experiment_products x
join experiment.approved_versions v on v.version_id = x.version_id
where v.experiment_id = %s and x.role = 'promo'
  and not exists (
      select from catalog.skus s
      join catalog.sku_prices c using (sku_id)
      where s.product_id = x.product_id
        and c.valid_from <= v.starts_at
        and (c.valid_to is null or c.valid_to > v.starts_at)
  )
"""


class PriceChange(NamedTuple):
    color: str
    size: str
    changed_at: datetime
    before: int
    after: int


class DiscountChange(NamedTuple):
    changed_at: datetime
    before: int
    after: int
    is_planned: bool | None  # None이면 승인한 할인율이 없는 비행사 상품이다


class ChangedProduct(NamedTuple):
    product_id: int
    unit_price: int | None  # 기준 시각의 값. 옵션마다 다르면 가장 낮은 값
    discount: int
    price_changes: list[PriceChange]
    discount_changes: list[DiscountChange]


class Discount(NamedTuple):
    starts_at: datetime
    ends_at: datetime
    bps: int | None  # None이면 금액을 깎는 할인이라 할인율이 없다


def promo_products_without_start_price(conn: psycopg.Connection, experiment_id: int) -> int:
    """행사를 시작할 때의 가격을 모르는 행사 상품의 수."""
    row = conn.execute(_WITHOUT_START_PRICE, [experiment_id]).fetchone()
    assert row is not None
    return row[0]


def changed_products(
    conn: psycopg.Connection, experiment_id: int, product_ids: list[int], first: date, last: date
) -> list[ChangedProduct]:
    """first부터 last까지 할인 전 가격이나 할인율이 바뀐 상품만 준다.

    비행사 상품이 실험을 시작하는 순간에 바뀐 것은 실험 내내 값이 같았으므로 세지 않는다.
    """
    since = datetime.combine(first, time(), KST)
    until = datetime.combine(last + timedelta(days=1), time(), KST)
    params = {"product_ids": product_ids, "since": since, "until": until}
    plan = conn.execute(_PLAN, [experiment_id]).fetchone()
    if plan is None:
        raise ValueError("승인된 실험이 아닙니다.")
    experiment_starts, promotion_starts, promotion_ends, now = plan
    approved: dict[int, int] = dict(conn.execute(_APPROVED, [experiment_id]).fetchall())

    def counted(product_id: int, at: datetime) -> bool:
        return product_id in approved or at > experiment_starts

    price_changes: dict[int, list[PriceChange]] = {}
    for product_id, *values in conn.execute(_PRICE_CHANGES, params).fetchall():
        change = PriceChange(*values)
        if counted(product_id, change.changed_at):
            price_changes.setdefault(product_id, []).append(change)

    discounts: dict[int, list[Discount]] = {}
    for product_id, *values in conn.execute(_DISCOUNTS, params).fetchall():
        discounts.setdefault(product_id, []).append(Discount(*values))

    rate_changes: dict[int, list[DiscountChange]] = {}
    for product_id, own in discounts.items():
        moments = {
            at
            for d in own
            for at in (d.starts_at, d.ends_at)
            if since <= at < until and at <= now and counted(product_id, at)
        }
        changes = discount_changes(
            own, moments, approved.get(product_id), promotion_starts, promotion_ends
        )
        if changes:
            rate_changes[product_id] = changes

    changed = [*(price_changes.keys() | rate_changes.keys())]
    unit_prices: dict[int, int] = dict(conn.execute(_UNIT_PRICES, [changed]).fetchall())
    return [
        ChangedProduct(
            product_id,
            unit_prices.get(product_id),
            _rate_at(discounts.get(product_id, []), now),
            price_changes.get(product_id, []),
            rate_changes.get(product_id, []),
        )
        for product_id in changed
    ]


def discount_changes(
    discounts: list[Discount],
    moments: set[datetime],
    approved: int | None,
    promotion_starts: datetime | None,
    promotion_ends: datetime | None,
) -> list[DiscountChange]:
    """moments 가운데 한 상품의 할인율이 바뀐 때.

    approved는 승인한 할인율이고, 비행사 상품이면 None이다.
    """
    changes: list[DiscountChange] = []
    for at in sorted(moments):
        before, after = _rate_at(discounts, at - datetime.resolution), _rate_at(discounts, at)
        if before == after:
            continue
        is_planned = None
        if approved is not None:
            # shortcut: 이번 행사의 프로모션이 하나일 때만 가린다. 여러 개를 담는
            # experiment_version_promotions가 DB에 생기면 거기서도 찾는다.
            if promotion_starts is None:
                raise ValueError("이번 행사의 프로모션을 몰라 정해진 할인인지 모릅니다.")
            started = (at, after) == (promotion_starts, approved)
            ended = (at, before, after) == (promotion_ends, approved, 0)
            is_planned = started or ended
        changes.append(DiscountChange(at, before, after, is_planned))
    return changes


def _rate_at(discounts: list[Discount], at: datetime) -> int:
    """at부터의 할인율."""
    # shortcut: 할인 두 개가 겹치면 큰 쪽이다. 시연 DB에는 겹친 할인이 없어 실제 규칙을 모른다.
    rate = 0
    for d in discounts:
        if d.starts_at <= at < d.ends_at:
            # 할인율로 적을 수 없다고 빼면 할인이 없었던 것으로 읽힌다.
            if d.bps is None:
                raise ValueError("정액 할인은 할인율로 나타낼 수 없습니다.")
            rate = max(rate, d.bps)
    return rate
