"""상세 조회와 유입 경로. 카드는 docs/tools/tools.md 3-2, 값을 가리는 규칙은 1절이다."""

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import get_args

import psycopg
from pydantic import JsonValue

from operis.contracts.tool_result import EntryPath, ProductConditions, ResultRow, ToolResult
from operis.data_access.posong.compared_rows import ComparedRow
from operis.data_access.posong.connection import Scenario
from operis.data_access.posong.products import experiment_products
from operis.data_access.posong.view_metrics import Views, compare_views, view_days
from operis.data_access.tools._compare import (
    LOW_COUNT,
    TOTAL,
    asked_days,
    compared_result,
    low_rows,
    pick_rows,
    to_row,
)
from operis.data_access.tools._run import InvalidInput, choose_products, run_tool

_ALLOWED = ("product_group", "product_codes", "period_from", "period_to", "entry_path")
_SEARCH_AND_LIST = "search_and_list"
# 줄마다 합칠 유입 경로
_PATHS: dict[str, Sequence[EntryPath]] = {
    TOTAL: get_args(EntryPath),
    **{path: [path] for path in get_args(EntryPath)},
    _SEARCH_AND_LIST: ["search", "list"],
}


def product_views(
    scenario: Scenario,
    as_of: datetime | None,
    experiment_id: int,
    query_no: int,
    params: Mapping[str, JsonValue],
) -> ToolResult:
    """params는 AI가 넣은 조건이고, 나머지는 코드가 넣는다. 실패해도 예외를 내지 않는다."""

    def read(conn: psycopg.Connection, conditions: ProductConditions) -> ToolResult:
        if conditions.product_group is None and conditions.product_codes is None:
            raise InvalidInput(
                "product_group과 product_codes 가운데 하나를 반드시 넣어 다시 조회하세요."
            )
        # 승인 전에는 상품 목록도 비어 있으므로, 승인됐는지를 보는 날짜를 먼저 읽는다.
        days = asked_days(view_days(conn, experiment_id), conditions, "상세 조회는")
        chosen = choose_products(experiment_products(conn, experiment_id), conditions)
        ids = [p.id for p in chosen]
        dates = [day.day for day in days if day.counted]

        def compare(rows: dict[str, Views]) -> dict[str, ComparedRow]:
            return compare_views(conn, experiment_id, dates, conditions.period_to, rows)

        rows: list[ResultRow] = []
        next_action = None
        sources = ["experiment.collection_day_coverage"]
        if not all(day.gaps for day in days):
            if path := conditions.entry_path:
                rows, next_action = pick_rows(
                    chosen,
                    [],
                    compare({path: ([path], ids), **{p.code: ([path], [p.id]) for p in chosen}}),
                    lambda unseen: (
                        compare({path: ([path], [p.id for p in unseen])})[path].customers
                    ),
                    top=path,
                    unit="회",
                )
            else:
                rows, next_action = pick_path_rows(
                    compare({key: (paths, ids) for key, paths in _PATHS.items()})
                )
            sources = ["experiment.customer_events", "experiment.assignments", *sources]
        gaps = [gap for day in days for gap in day.gaps]
        return compared_result(
            query_no, as_of, conditions, chosen, rows, sources, gaps, next_action
        )

    return run_tool(
        read, allowed=_ALLOWED, scenario=scenario, as_of=as_of, query_no=query_no, params=params
    )


def pick_path_rows(compared: dict[str, ComparedRow]) -> tuple[list[ResultRow], str | None]:
    """유입 경로의 줄에서 고객이 적은 값을 가린다. 뒤의 값은 next_action에 넣을 글이다."""
    low = low_rows(compared)
    # 합친 줄을 보여 주면 다른 경로를 빼서 가린 경로의 값을 알 수 있다.
    if low & {"search", "list"}:
        low.add(_SEARCH_AND_LIST)
    if low:
        low.add(TOTAL)
    rows = [
        to_row(key, None if key in low else row.comparison, "회") for key, row in compared.items()
    ]
    return rows, LOW_COUNT if low else None
