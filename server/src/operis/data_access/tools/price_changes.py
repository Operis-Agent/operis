"""가격 변경. 카드는 docs/tools/tools.md 3-4다."""

from collections.abc import Mapping
from datetime import datetime
from itertools import groupby

import psycopg
from pydantic import JsonValue

from operis.contracts.tool_result import KST, ProductConditions, ResultRow, ToolResult
from operis.data_access.posong.connection import Scenario
from operis.data_access.posong.experiment_days import started_days
from operis.data_access.posong.price_records import ChangedProduct, changed_products
from operis.data_access.posong.products import experiment_products
from operis.data_access.tools._run import MAX_PRODUCTS, asked_days, choose_products, run_tool

_ALLOWED = ("product_group", "product_codes", "period_from", "period_to")


def price_changes(
    scenario: Scenario,
    as_of: datetime | None,
    experiment_id: int,
    query_no: int,
    params: Mapping[str, JsonValue],
) -> ToolResult:
    """params는 AI가 넣은 조건이고, 나머지는 코드가 넣는다. 실패해도 예외를 내지 않는다."""

    def read(conn: psycopg.Connection, conditions: ProductConditions) -> ToolResult:
        # 승인 전에는 상품 목록도 비어 있으므로, 승인됐는지를 보는 날짜를 먼저 읽는다.
        asked_days(started_days(conn, experiment_id), conditions, "가격은")
        chosen = choose_products(experiment_products(conn, experiment_id), conditions)
        codes = {p.id: p.code for p in chosen}
        changed = changed_products(
            conn, experiment_id, [*codes], conditions.period_from, conditions.period_to
        )
        # 가격 오류가 생략한 상품에 숨지 않게 먼저 둔다.
        changed.sort(
            key=lambda c: (
                not any(d.is_planned is False for d in c.discount_changes),
                codes[c.product_id],
            )
        )
        shown, omitted = changed[:MAX_PRODUCTS], changed[MAX_PRODUCTS:]

        next_action = None
        if omitted:
            next_action = (
                f"바뀐 상품 {len(omitted)}개를 생략했습니다. 생략한 "
                f"{', '.join(codes[c.product_id] for c in omitted)}도 이 기간에 바뀌었습니다. "
                "번호로 다시 조회하세요."
            )
        elif not changed:
            next_action = (
                f"고른 상품 {len(chosen)}개는 이 기간에 할인 전 가격과 할인율이 바뀌지 않았습니다."
            )
        named = {codes[c.product_id] for c in shown} | set(conditions.product_codes or [])
        return ToolResult(
            query_no=query_no,
            status="ok",
            rows=[_to_row(codes[c.product_id], c) for c in shown],
            product_names={p.code: p.name for p in chosen if p.code in named},
            shared_by_both=True,
            conditions=conditions.model_dump(mode="json") | {"product_count": len(chosen)},
            as_of=as_of,
            sources=[
                "catalog.sku_prices",
                "catalog.skus",
                "marketing.promotion_terms",
                "marketing.promotion_products",
                "marketing.promotion_status_periods",
                "marketing.promotions",
                "experiment.experiment_products",
            ],
            gaps=None,
            next_action=next_action,
        )

    return run_tool(
        read,
        allowed=_ALLOWED,
        products_required=True,
        scenario=scenario,
        as_of=as_of,
        query_no=query_no,
        params=params,
    )


def _to_row(code: str, changed: ChangedProduct) -> ResultRow:
    # 같은 시각에 같은 값으로 바뀐 옵션끼리 한 칸으로 묶는다. 그 순서로 읽어 왔다.
    by_change = groupby(changed.price_changes, lambda c: (c.changed_at, c.before, c.after))
    return ResultRow(
        row_key=code,
        status="ok",
        values={
            "unit_price": changed.unit_price,
            "discount_rate": _percent(changed.discount),
            "unit_price_changes": [
                {
                    "changed_at": at.astimezone(KST).isoformat(),
                    "before": before,
                    "after": after,
                    "options": [{"color_code": c.color, "size_code": c.size} for c in options],
                }
                for (at, before, after), options in by_change
            ],
            "discount_changes": [
                {
                    "changed_at": d.changed_at.astimezone(KST).isoformat(),
                    "before": _percent(d.before),
                    "after": _percent(d.after),
                    "is_planned": d.is_planned,
                }
                for d in changed.discount_changes
            ],
        },
        # 가격은 원이고 할인율은 %라 하나로 적을 수 없다.
        unit=None,
        diff=None,
        verdict=None,
    )


def _percent(bps: int) -> int | float:
    return bps / 100 if bps % 100 else bps // 100
