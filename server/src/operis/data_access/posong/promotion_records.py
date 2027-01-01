"""이번 행사 말고 상품이 들어 있던 다른 행사."""

from datetime import date, datetime
from typing import NamedTuple

import psycopg

_THIS = "select promotion_id from experiment.experiments where experiment_id = %s"

# 상태가 언제 바뀌었는지는 뷰에 없어 원래 테이블을 읽는다. asof_promotion_status는 지금 상태만
# 보여 줘, 물은 기간에 멈춰 있던 행사를 가릴 수 없다. 시작한 시각이 기준 시각보다 뒤인 줄은 뺀다.
_OTHERS = """
select m.promotion_code, m.name, m.starts_at, m.ends_at,
       array_agg(distinct p.product_code order by p.product_code)
from marketing.promotions m
join marketing.promotion_status_periods s on s.promotion_id = m.promotion_id
join marketing.promotion_products x on x.promotion_id = m.promotion_id
join catalog.products p on p.product_id = x.product_id
where m.promotion_id <> %(this)s
  and p.product_id = any(%(product_ids)s)
  and s.status = 'active'
  and greatest(s.valid_from, x.valid_from) <= experiment.clock()
  -- 행사가 열려 있던 때, 상품이 들어 있던 때, 물은 기간이 함께 만난다.
  and greatest(s.valid_from, x.valid_from, %(first)s::timestamp at time zone 'Asia/Seoul')
      < least(s.valid_to, x.valid_to, (%(last)s::date + 1)::timestamp at time zone 'Asia/Seoul')
group by m.promotion_id
order by m.starts_at, m.promotion_code
"""


class Promotion(NamedTuple):
    code: str
    name: str
    starts_at: datetime
    ends_at: datetime  # 예정된 시각
    product_codes: list[str]  # 물은 상품 가운데 물은 기간에 들어 있던 것


def other_promotions_between(
    conn: psycopg.Connection, experiment_id: int, product_ids: list[int], first: date, last: date
) -> list[Promotion]:
    """first부터 last까지 열려 있었고 그때 상품이 들어 있던 행사."""
    # shortcut: 이번 행사의 프로모션이 하나일 때만 가린다. 여러 개를 담는
    # experiment_version_promotions가 DB에 생기면 거기서도 찾는다.
    this = conn.execute(_THIS, [experiment_id]).fetchone()
    if this is None or this[0] is None:
        raise ValueError("이번 행사의 프로모션을 몰라 다른 행사를 가릴 수 없습니다.")
    params = {"this": this[0], "product_ids": product_ids, "first": first, "last": last}
    return [Promotion(*row) for row in conn.execute(_OTHERS, params).fetchall()]
