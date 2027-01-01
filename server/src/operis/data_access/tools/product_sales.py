"""상품별 결제액. 카드는 docs/tools/tools.md 3-1, 값을 가리는 규칙은 1절이다."""

from collections.abc import Mapping
from datetime import datetime

import psycopg
from pydantic import JsonValue

from operis.contracts.tool_result import Gap, ProductConditions, ResultRow, ToolResult
from operis.data_access.posong.connection import Scenario
from operis.data_access.posong.products import Product, experiment_products
from operis.data_access.posong.sales_metrics import compare_rows, count_buyers, sales_days
from operis.data_access.tools._compare import OTHERS, TOTAL, asked_days, compared_result, pick_rows
from operis.data_access.tools._run import choose_products, run_tool

_ALLOWED = ("product_group", "product_codes", "period_from", "period_to")


def product_sales(
    scenario: Scenario,
    as_of: datetime | None,
    experiment_id: int,
    query_no: int,
    params: Mapping[str, JsonValue],
) -> ToolResult:
    """params는 AI가 넣은 조건이고, 나머지는 코드가 넣는다. 실패해도 예외를 내지 않는다."""

    def read(conn: psycopg.Connection, conditions: ProductConditions) -> ToolResult:
        # 승인 전에는 상품 목록도 비어 있으므로, 승인됐는지를 보는 날짜를 먼저 읽는다.
        days = asked_days(sales_days(conn, experiment_id), conditions, "결제액은")
        products = experiment_products(conn, experiment_id)
        chosen = choose_products(products, conditions)
        dates = [day.day for day in days if day.usable]

        rows: list[ResultRow] = []
        next_action = None
        sources = ["experiment.asof_sales_day_coverage", "experiment.collection_day_coverage"]
        if dates:
            others: list[Product] = []
            if conditions.product_codes and all(p.role != "promo" for p in chosen):
                others = [p for p in products if p.role != "promo" and p not in chosen]
            ids_by_row = {TOTAL: [p.id for p in chosen], **{p.code: [p.id] for p in chosen}}
            if others:
                ids_by_row[OTHERS] = [p.id for p in others]
            rows, next_action = pick_rows(
                chosen,
                others,
                compare_rows(conn, experiment_id, dates, conditions.period_to, ids_by_row),
                lambda unseen: count_buyers(conn, experiment_id, dates, [p.id for p in unseen]),
                top=TOTAL,
                unit="원",
            )
            sources = ["experiment.assigned_order_items", "experiment.assignments"]
        gaps = [Gap(from_=d.gap_from, to=d.gap_to, arm="both") for d in days if not d.usable]
        return compared_result(
            query_no, as_of, conditions, chosen, rows, sources, gaps, next_action
        )

    return run_tool(
        read, allowed=_ALLOWED, scenario=scenario, as_of=as_of, query_no=query_no, params=params
    )
