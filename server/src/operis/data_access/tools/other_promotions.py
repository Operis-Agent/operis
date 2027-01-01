"""다른 행사. 카드는 docs/tools/tools.md 3-5다."""

from collections.abc import Mapping
from datetime import datetime

import psycopg
from pydantic import JsonValue

from operis.contracts.tool_result import KST, ProductConditions, ResultRow, ToolResult
from operis.data_access.posong.connection import Scenario
from operis.data_access.posong.experiment_days import started_days
from operis.data_access.posong.products import experiment_products
from operis.data_access.posong.promotion_records import Promotion, other_promotions_between
from operis.data_access.tools._run import MAX_PRODUCTS, asked_days, choose_products, run_tool

_ALLOWED = ("product_group", "product_codes", "period_from", "period_to")


def other_promotions(
    scenario: Scenario,
    as_of: datetime | None,
    experiment_id: int,
    query_no: int,
    params: Mapping[str, JsonValue],
) -> ToolResult:
    """params는 AI가 넣은 조건이고, 나머지는 코드가 넣는다. 실패해도 예외를 내지 않는다."""

    def read(conn: psycopg.Connection, conditions: ProductConditions) -> ToolResult:
        # 승인 전에는 상품 목록도 비어 있으므로, 승인됐는지를 보는 날짜를 먼저 읽는다.
        asked_days(started_days(conn, experiment_id), conditions, "다른 행사는")
        chosen = choose_products(experiment_products(conn, experiment_id), conditions)
        found = other_promotions_between(
            conn,
            experiment_id,
            [p.id for p in chosen],
            conditions.period_from,
            conditions.period_to,
        )

        guides = [
            f"{promotion.code}에 든 상품 {omitted}개를 생략했습니다. "
            "궁금한 상품은 번호로 다시 조회하세요."
            for promotion in found
            if (omitted := len(promotion.product_codes) - MAX_PRODUCTS) > 0
        ]
        if not found:
            guides.append(f"고른 상품 {len(chosen)}개는 이 기간에 다른 행사에 들지 않았습니다.")
        named = {code for promotion in found for code in promotion.product_codes[:MAX_PRODUCTS]}
        named |= set(conditions.product_codes or [])
        return ToolResult(
            query_no=query_no,
            status="ok",
            rows=[_to_row(promotion) for promotion in found],
            product_names={p.code: p.name for p in chosen if p.code in named},
            shared_by_both=True,
            conditions=conditions.model_dump(mode="json") | {"product_count": len(chosen)},
            as_of=as_of,
            sources=[
                "marketing.promotions",
                "marketing.promotion_products",
                "marketing.promotion_status_periods",
            ],
            gaps=None,
            next_action=" ".join(guides) or None,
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


def _to_row(promotion: Promotion) -> ResultRow:
    return ResultRow(
        row_key=promotion.code,
        status="ok",
        values={
            "promotion_name": promotion.name,
            "starts_at": promotion.starts_at.astimezone(KST).isoformat(),
            "ends_at": promotion.ends_at.astimezone(KST).isoformat(),
            "product_codes": [*promotion.product_codes[:MAX_PRODUCTS]],
        },
        unit=None,
        diff=None,
        verdict=None,
    )
