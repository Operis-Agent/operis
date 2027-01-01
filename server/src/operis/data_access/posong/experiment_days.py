"""실험 기간의 날짜. 마감은 asof_sales_day_coverage와 같은 다음 날 오전 6시다."""

from datetime import date
from typing import NamedTuple

from operis.contracts.tool_result import Gap

# SQL의 from 뒤에 붙이면 d가 첫날부터 마지막 날까지 하루에 한 줄이다.
# 승인된 실험이 아니면 줄이 없다.
EXPERIMENT_DAYS = """(
    select v.experiment_id, g::date as day,
           experiment.clock() >= (g::date + 1 + time '06:00') at time zone 'Asia/Seoul' as is_over,
           g::date::timestamp at time zone 'Asia/Seoul' as starts_at,
           (g::date + 1)::timestamp at time zone 'Asia/Seoul' as ends_at
    from experiment.approved_versions v
    cross join generate_series(
        (v.starts_at at time zone 'Asia/Seoul')::date,
        ((v.ends_at - interval '1 microsecond') at time zone 'Asia/Seoul')::date,
        interval '1 day'
    ) g
    where v.experiment_id = %(experiment_id)s
) d
"""


class ExperimentDay(NamedTuple):
    day: date
    closed: bool  # 물을 수 있는 날. 결제액과 조회는 마감한 뒤, 재고는 그날이 시작한 뒤다
    counted: bool  # 그날의 값을 합계에 넣는다
    gaps: list[Gap]
