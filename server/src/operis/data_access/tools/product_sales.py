"""상품별 결제액. 카드는 docs/tools/tools.md 3-1, 값을 가리는 규칙은 1절이다."""

from collections.abc import Callable, Mapping
from datetime import datetime

import psycopg
from pydantic import JsonValue

from operis.contracts.tool_result import Diff, Gap, ProductConditions, ResultRow, ToolResult
from operis.data_access.metrics import Comparison
from operis.data_access.posong.connection import Scenario
from operis.data_access.posong.products import Product, experiment_products
from operis.data_access.posong.sales_metrics import (
    RowSales,
    SalesDay,
    compare_rows,
    count_buyers,
    sales_days,
)
from operis.data_access.tools._run import InvalidInput, choose_products, run_tool

_ALLOWED = ("product_group", "product_codes", "period_from", "period_to")
_MAX_PRODUCTS = 10
_MIN_BUYERS = 5
_TOTAL, _OTHERS = "total", "other_non_promo"

_MISSING = (
    "이 기간은 기록이 빠져 값을 모릅니다. 0이 아닙니다. "
    "기간을 넓혀 다시 보거나, 이 기간은 '미확인 · 기록이 빠짐'으로 두세요."
)
_LOW_COUNT = (
    "고객이 너무 적거나, 보여 주면 고객이 적은 다른 줄의 값을 알 수 있어 비웠습니다. "
    "기간이나 상품을 넓혀 다시 보거나, '미확인 · 고객 수 적음'으로 두세요."
)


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
        days = _asked_days(sales_days(conn, experiment_id), conditions)
        products = experiment_products(conn, experiment_id)
        chosen = choose_products(products, conditions)
        dates = [day.day for day in days if day.usable]

        if dates:
            others: list[Product] = []
            if conditions.product_codes and all(p.role != "promo" for p in chosen):
                others = [p for p in products if p.role != "promo" and p not in chosen]
            ids_by_row = {_TOTAL: [p.id for p in chosen], **{p.code: [p.id] for p in chosen}}
            if others:
                ids_by_row[_OTHERS] = [p.id for p in others]
            rows, next_action = pick_rows(
                chosen,
                others,
                compare_rows(conn, experiment_id, dates, conditions.period_to, ids_by_row),
                lambda unseen: count_buyers(conn, experiment_id, dates, [p.id for p in unseen]),
            )
            sources = ["experiment.assigned_order_items", "experiment.assignments"]
        else:
            rows, next_action = [], _MISSING
            sources = [
                "experiment.asof_sales_day_coverage",
                "experiment.collection_day_coverage",
            ]

        named = {row.row_key for row in rows} | set(conditions.product_codes or [])
        return ToolResult(
            query_no=query_no,
            status="ok" if dates else "missing",
            rows=rows,
            product_names={p.code: p.name for p in chosen if p.code in named},
            shared_by_both=False,
            conditions=conditions.model_dump(mode="json") | {"product_count": len(chosen)},
            as_of=as_of,
            sources=sources,
            gaps=[Gap(from_=d.gap_from, to=d.gap_to, arm="both") for d in days if not d.usable],
            next_action=next_action,
        )

    return run_tool(
        read, allowed=_ALLOWED, scenario=scenario, as_of=as_of, query_no=query_no, params=params
    )


def _asked_days(days: list[SalesDay], conditions: ProductConditions) -> list[SalesDay]:
    if not days:
        raise ValueError("승인된 실험이 아닙니다.")
    first, last = days[0].day, days[-1].day
    if conditions.period_from < first or conditions.period_to > last:
        raise InvalidInput(f"실험 기간인 {first}부터 {last}까지의 날짜로 다시 조회하세요.")
    asked = [day for day in days if conditions.period_from <= day.day <= conditions.period_to]
    if not asked[-1].closed:
        closed = [day.day for day in days if day.closed]
        raise InvalidInput(
            f"{conditions.period_to}의 결제액은 아직 집계 중입니다. "
            + (f"끝일을 {closed[-1]}까지로 넣어 다시 조회하세요." if closed else "")
        )
    return asked


def pick_rows(
    chosen: list[Product],
    others: list[Product],
    sales: dict[str, RowSales],
    count_unseen: Callable[[list[Product]], dict[str, int]],
) -> tuple[list[ResultRow], str | None]:
    """보여 줄 줄을 고르고 고객이 적은 값을 가린다. 뒤의 값은 next_action에 넣을 글이다."""
    low = {key for key, row in sales.items() if any(map(_is_low, row.buyers.values()))}
    # 비행사 상품 전체에서 둘 가운데 하나를 빼면 다른 하나를 알 수 있다.
    if others and low & {_TOTAL, _OTHERS}:
        low |= {_TOTAL, _OTHERS}

    # 순서만 봐도 가린 금액의 범위를 알 수 있어, 가릴 상품은 순서에 넣지 않고 맨 뒤에 둔다.
    ranked = sorted(
        (p for p in chosen if p.code not in low),
        key=lambda p: (sales[p.code].comparison.diff, p.code),
    )
    shown = ranked[:_MAX_PRODUCTS]
    # 합계에서 보이는 상품을 빼면 나머지의 값이 나온다. 그 고객이 적으면 상품을 하나 더 가린다.
    for arm in ("A", "B"):
        unseen = [p for p in chosen if p not in shown] + (others if _OTHERS in low else [])
        bought = [p for p in shown if sales[p.code].buyers[arm]]
        if bought and _is_low(count_unseen(unseen).get(arm, 0)):
            extra = min(bought, key=lambda p: (sales[p.code].buyers[arm], p.code))
            shown.remove(extra)
            low.add(extra.code)

    hidden = [p for p in chosen if p.code in low]
    room = _MAX_PRODUCTS - len(shown)
    listed = shown + hidden[:room]
    keys = [_TOTAL, *(p.code for p in listed), *([_OTHERS] if others else [])]

    guides = [_LOW_COUNT] if low & set(keys) else []
    if omitted := len(chosen) - len(listed):
        guides.append(f"상품 {omitted}개를 생략했습니다.")
        if shown:
            guides.append(f"많이 줄어든 상품부터 {len(shown)}개만 적었습니다.")
        if omitted_low := len(hidden[room:]):
            guides.append(
                f"생략한 상품 가운데 {omitted_low}개는 고객이 적어 순서에 넣지 않았습니다."
            )
    rows = [_to_row(key, None if key in low else sales[key].comparison) for key in keys]
    return rows, " ".join(guides) or None


def _is_low(buyers: int) -> bool:
    return 0 < buyers < _MIN_BUYERS


def _to_row(key: str, comparison: Comparison | None) -> ResultRow:
    if comparison is None:
        return ResultRow(
            row_key=key, status="low_count", values=None, unit="원", diff=None, verdict=None
        )
    c = comparison
    return ResultRow(
        row_key=key,
        status="ok",
        values={"per_customer_a": round(c.a_value, 2), "per_customer_b": round(c.b_value, 2)},
        unit="원",
        diff=Diff(
            value=round(c.diff, 2),
            ci_low=None if c.ci_low is None else round(c.ci_low, 2),
            ci_high=None if c.ci_high is None else round(c.ci_high, 2),
        ),
        verdict=c.verdict,
    )
