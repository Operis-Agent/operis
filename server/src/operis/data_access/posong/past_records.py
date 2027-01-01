"""지난 행사의 기록과, 그것과 견줄 이번 행사의 조건."""

from datetime import date
from typing import Any, Literal, NamedTuple

import psycopg
from psycopg.rows import class_row

from operis.contracts.document_search import SecurityLevel

# shortcut: Operis로 실험한 행사의 기록(experiment_id가 있는 줄)은 아직 읽지 않는다.
# 최종 결정을 저장하는 API가 생기면 이름, 조건, 결정을 실험에서 찾아 더한다.
_PAST_RECORDS = """
select record_code, event_name, period_start, period_end, slot_location, product_group,
       discount_bps, past_decision as decision, past_decision_reason as decision_reason,
       metrics, security_level
from experiment.promotion_records
where experiment_id is null
  and confirmed_at <= experiment.clock()  -- 초안은 비어 있어 여기서 빠진다
  and past_decision is not null
order by period_start desc, record_code
"""

_CURRENT_EVENT = """
select s.name as slot_location, v.discount_bps,
       (v.starts_at at time zone 'Asia/Seoul')::date as period_start,
       ((v.ends_at - interval '1 microsecond') at time zone 'Asia/Seoul')::date as period_end,
       v.starts_at <= experiment.clock() as has_started,
       -- 마지막 날은 다음 날 오전 6시에 마감한다(experiment_days.py).
       experiment.clock() >= (
           ((v.ends_at - interval '1 microsecond') at time zone 'Asia/Seoul')::date
           + 1 + time '06:00'
       ) at time zone 'Asia/Seoul' as is_over,
       array(
           select distinct c.name
           from experiment.experiment_products x
           join catalog.products p using (product_id)
           join catalog.categories c using (category_id)
           where x.version_id = v.version_id and x.role = 'promo'
           order by c.name
       ) as categories
from experiment.approved_versions v
join experiment.experiments e using (experiment_id)
join experiment.home_slots s using (slot_id)
where v.experiment_id = %s
"""


class PastRecord(NamedTuple):
    record_code: str
    event_name: str
    period_start: date
    period_end: date
    slot_location: str | None
    product_group: str | None
    discount_bps: int | None
    decision: Literal["expand", "keep", "hold"]
    decision_reason: str | None
    metrics: dict[str, Any]
    security_level: SecurityLevel


class CurrentEvent(NamedTuple):
    slot_location: str
    discount_bps: int | None
    period_start: date
    period_end: date
    has_started: bool
    is_over: bool  # 마지막 날까지 마감했다
    categories: list[str]  # 행사 상품의 분류 이름


def past_records(conn: psycopg.Connection) -> list[PastRecord]:
    """최종 결정까지 저장한 기록. 최근 행사가 먼저다."""
    with conn.cursor(row_factory=class_row(PastRecord)) as cur:
        return cur.execute(_PAST_RECORDS).fetchall()


def current_event(conn: psycopg.Connection, experiment_id: int) -> CurrentEvent | None:
    """승인된 실험이 아니면 None이다."""
    with conn.cursor(row_factory=class_row(CurrentEvent)) as cur:
        return cur.execute(_CURRENT_EVENT, [experiment_id]).fetchone()
