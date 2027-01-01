"""재고와 품절. 카드는 docs/tools/tools.md 3-3이다."""

from collections.abc import Mapping
from datetime import datetime

import psycopg
from pydantic import JsonValue

from operis.contracts.tool_result import KST, ProductConditions, ResultRow, ToolResult
from operis.data_access.posong.connection import Scenario
from operis.data_access.posong.experiment_days import started_days
from operis.data_access.posong.products import Product, experiment_products
from operis.data_access.posong.stock_records import (
    Option,
    Stockout,
    stock_options,
    stockouts_between,
)
from operis.data_access.tools._run import (
    MAX_PRODUCTS,
    InvalidInput,
    asked_days,
    choose_products,
    run_tool,
)

_ALLOWED = ("product_group", "product_codes", "period_from", "period_to", "size_code")


def stock(
    scenario: Scenario,
    as_of: datetime | None,
    experiment_id: int,
    query_no: int,
    params: Mapping[str, JsonValue],
) -> ToolResult:
    """params는 AI가 넣은 조건이고, 나머지는 코드가 넣는다. 실패해도 예외를 내지 않는다."""

    def read(conn: psycopg.Connection, conditions: ProductConditions) -> ToolResult:
        # 승인 전에는 상품 목록도 비어 있으므로, 승인됐는지를 보는 날짜를 먼저 읽는다.
        asked_days(started_days(conn, experiment_id), conditions, "재고는")
        chosen = choose_products(experiment_products(conn, experiment_id), conditions)
        ids = [p.id for p in chosen]
        options = stock_options(conn, ids)
        stockouts = stockouts_between(conn, ids, conditions.period_from, conditions.period_to)

        products = chosen
        if (size := conditions.size_code) is not None:
            sizes = dict.fromkeys(o.size for o in options)
            options = [o for o in options if o.size == size]
            stockouts = [s for s in stockouts if s.size == size]
            with_size = {o.product_id for o in options}
            products = [p for p in chosen if p.id in with_size]
            if not products:
                raise InvalidInput(
                    f"고른 상품에 없는 사이즈입니다. {', '.join(sizes)} 가운데 하나를 넣거나 "
                    "비워서 다시 조회하세요."
                )

        rows, guides = pick_stock_rows(products, options, stockouts, size)
        if without := len(chosen) - len(products):
            guides.append(f"고른 상품 가운데 {without}개는 그 사이즈가 없어 뺐습니다.")
        named = {row.row_key for row in rows} | set(conditions.product_codes or [])
        return ToolResult(
            query_no=query_no,
            status="ok",
            rows=rows,
            product_names={p.code: p.name for p in chosen if p.code in named},
            shared_by_both=True,
            conditions=conditions.model_dump(mode="json") | {"product_count": len(products)},
            as_of=as_of,
            sources=[
                "experiment.asof_stockout_periods",
                "experiment.asof_inventories",
                "catalog.skus",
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


def pick_stock_rows(
    products: list[Product],
    options: list[Option],
    stockouts: list[Stockout],
    size: str | None = None,
) -> tuple[list[ResultRow], list[str]]:
    """품절이 있던 상품, 재고 기록이 없는 상품, 나머지 순서로 고른다.

    뒤의 값은 next_action에 넣을 글이다. 보여 주지 않은 품절이 '없음'으로 읽히지 않게 한다.
    """
    sold_out = {s.product_id for s in stockouts}
    unknown = {p.id for p in products} - {o.product_id for o in options}
    unknown |= {o.product_id for o in options if o.quantity is None}
    ranked = sorted(products, key=lambda p: (p.id not in sold_out, p.id not in unknown, p.code))
    shown, omitted = ranked[:MAX_PRODUCTS], ranked[MAX_PRODUCTS:]

    guides: list[str] = []
    if unknown:
        guides.append(
            f"{_codes(products, unknown)}에는 재고 기록이 없는 옵션이 있어 품절이었는지 모릅니다. "
            "품절이 없었다는 뜻이 아닙니다."
        )
    if omitted:
        # 다른 사이즈는 품절이었을 수 있다.
        of_size = f"{size} 사이즈의 " if size else ""
        clear = sum(p.id not in sold_out | unknown for p in omitted)
        guides.append(
            f"상품 {len(omitted)}개를 생략했습니다. "
            f"그 가운데 {clear}개는 이 기간에 {of_size}품절이 없었습니다."
        )
        if more := _codes(omitted, sold_out):
            guides.append(f"생략한 {more}에는 품절이 있었습니다. 번호로 다시 조회하세요.")
    return [_to_row(p, options, stockouts, p.id in unknown) for p in shown], guides


def _codes(products: list[Product], ids: set[int]) -> str:
    return ", ".join(p.code for p in products if p.id in ids)


def _to_row(
    product: Product, options: list[Option], stockouts: list[Stockout], unknown: bool
) -> ResultRow:
    # 색상이 여럿이면 합친다. 하나라도 모르면 합도 모른다.
    own = [o for o in options if o.product_id == product.id]
    stock_by_size: dict[str, JsonValue] = {}
    for size in dict.fromkeys(o.size for o in own):
        quantities = [o.quantity for o in own if o.size == size]
        stock_by_size[size] = None if None in quantities else sum(filter(None, quantities))
    found: list[JsonValue] = [
        {
            "color_code": s.color,
            "size_code": s.size,
            "started_at": s.started_at.astimezone(KST).isoformat(),
            "ended_at": s.ended_at and s.ended_at.astimezone(KST).isoformat(),
        }
        for s in stockouts
        if s.product_id == product.id
    ]
    return ResultRow(
        row_key=product.code,
        status="ok",
        values={
            # 빈 목록은 '찾아봤는데 없음'이라, 모르는 상품에는 쓰지 않는다.
            "stockouts": None if unknown and not found else found,
            "stock_by_size": stock_by_size,
        },
        unit="개",
        diff=None,
        verdict=None,
    )
