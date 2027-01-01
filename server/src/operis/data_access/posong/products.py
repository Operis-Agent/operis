"""상품의 번호, 이름, 이번 실험에서 맡은 자리."""

from typing import Literal, NamedTuple

import psycopg

# 행사 상품과 비교 상품은 승인할 때 고정한 목록으로 가른다(docs/common/company-db.md 2절).
_PRODUCTS = """
select p.product_id, p.product_code, p.name, x.role
from catalog.products p
left join experiment.experiment_products x
    on x.product_id = p.product_id
    and x.version_id = (
        select version_id from experiment.approved_versions where experiment_id = %s
    )
order by p.product_code
"""


class Product(NamedTuple):
    id: int
    code: str
    name: str
    role: Literal["promo", "comparison"] | None


def experiment_products(conn: psycopg.Connection, experiment_id: int) -> list[Product]:
    return [Product(*row) for row in conn.execute(_PRODUCTS, [experiment_id]).fetchall()]
