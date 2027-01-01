"""줄마다 묶은 금액이나 횟수를 비교한다. 규칙은 docs/data-dashboard/metrics.md 1, 3절."""

from dataclasses import dataclass
from datetime import date
from typing import Any, LiteralString

import psycopg

from operis.data_access.metrics import Comparison, GroupSums, compare

# 고객마다 먼저 더한 뒤 제곱한다. 한 고객이 여러 상품을 사거나 봐도 합친 줄에서는 한 명이다.
_ROW_SUMS = """
, row_amounts as (
    select r.row_key, x.arm_code, x.customer_id, sum(x.amount) as amount
    from unnest(%(row_keys)s::text[], %(row_parts)s::text[]) r (row_key, part)
    join amounts x using (part)
    group by r.row_key, x.arm_code, x.customer_id
), assigned as (
    select arm_code, count(*) as n
    from experiment.assignments
    where experiment_id = %(experiment_id)s
      and assigned_at < (%(day)s + 1)::timestamp at time zone 'Asia/Seoul'
    group by arm_code
)
select k.row_key, a.arm_code, a.n, count(r.customer_id),
       coalesce(sum(r.amount), 0), coalesce(sum(r.amount * r.amount), 0)
from unnest(%(keys)s::text[]) k (row_key)
cross join assigned a
left join row_amounts r on r.row_key = k.row_key and r.arm_code = a.arm_code
group by k.row_key, a.arm_code, a.n
"""


@dataclass(frozen=True)
class ComparedRow:
    comparison: Comparison
    customers: dict[str, int]  # 그룹마다 사거나 본 고객 수. 모두 환불한 고객도 센다.


def compare_amounts(
    conn: psycopg.Connection,
    amounts: LiteralString,
    params: dict[str, Any],
    experiment_id: int,
    day: date,
    parts_by_row: dict[str, list[str]],
) -> dict[str, ComparedRow]:
    """줄마다 묶은 part의 값을 더해 비교한다. 나누는 수는 day까지 배정된 고객 수다.

    amounts는 arm_code, customer_id, part, amount를 고르는 SQL이고, params는 여기에 넣을 값이다.
    """
    pairs = [(key, part) for key, parts in parts_by_row.items() for part in parts]
    rows = conn.execute(
        "with amounts as materialized (" + amounts + ")" + _ROW_SUMS,
        params
        | {
            "experiment_id": experiment_id,
            "day": day,
            "keys": list(parts_by_row),
            "row_keys": [key for key, _ in pairs],
            "row_parts": [part for _, part in pairs],
        },
    ).fetchall()
    sums = {(key, arm): GroupSums(n, s1, s2) for key, arm, n, _, s1, s2 in rows}
    customers = {(key, arm): count for key, arm, _, count, _, _ in rows}
    empty = GroupSums(0, 0, 0)
    result: dict[str, ComparedRow] = {}
    for key in parts_by_row:
        comparison = compare(sums.get((key, "A"), empty), sums.get((key, "B"), empty))
        if comparison is None:
            raise ValueError(f"고객이 배정되지 않은 그룹이 있습니다: {day}")
        result[key] = ComparedRow(comparison, {arm: customers[key, arm] for arm in ("A", "B")})
    return result
