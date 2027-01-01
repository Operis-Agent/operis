"""두 그룹을 비교하는 도구가 함께 쓰는 것. 값을 가리는 규칙은 docs/tools/tools.md 1절이다."""

from collections.abc import Callable
from datetime import datetime
from typing import Literal

from operis.contracts.tool_result import Diff, Gap, ProductConditions, ResultRow, ToolResult
from operis.data_access.metrics import Comparison
from operis.data_access.posong.compared_rows import ComparedRow
from operis.data_access.posong.products import Product
from operis.data_access.posong.sales_metrics import SalesDay
from operis.data_access.posong.view_metrics import ViewDay
from operis.data_access.tools._run import InvalidInput

Unit = Literal["원", "회"]

TOTAL, OTHERS = "total", "other_non_promo"
_MAX_PRODUCTS = 10
_MIN_CUSTOMERS = 5
_DIGITS: dict[Unit, int] = {"원": 2, "회": 5}

_MISSING = (
    "이 기간은 기록이 빠져 값을 모릅니다. 0이 아닙니다. "
    "기간을 넓혀 다시 보거나, 이 기간은 '미확인 · 기록이 빠짐'으로 두세요."
)
LOW_COUNT = (
    "고객이 너무 적거나, 보여 주면 고객이 적은 다른 줄의 값을 알 수 있어 비웠습니다. "
    "기간이나 상품을 넓혀 다시 보거나, '미확인 · 고객 수 적음'으로 두세요."
)


def asked_days[Day: (SalesDay, ViewDay)](
    days: list[Day], conditions: ProductConditions, subject: str
) -> list[Day]:
    """실험 기간 가운데 물은 날. subject는 안내의 주어("결제액은")다."""
    if not days:
        raise ValueError("승인된 실험이 아닙니다.")
    first, last = days[0].day, days[-1].day
    if conditions.period_from < first or conditions.period_to > last:
        raise InvalidInput(f"실험 기간인 {first}부터 {last}까지의 날짜로 다시 조회하세요.")
    asked = [day for day in days if conditions.period_from <= day.day <= conditions.period_to]
    if not asked[-1].closed:
        closed = [day.day for day in days if day.closed]
        raise InvalidInput(
            f"{conditions.period_to}의 {subject} 아직 집계 중입니다. "
            + (f"끝일을 {closed[-1]}까지로 넣어 다시 조회하세요." if closed else "")
        )
    return asked


def pick_rows(
    chosen: list[Product],
    others: list[Product],
    compared: dict[str, ComparedRow],
    count_unseen: Callable[[list[Product]], dict[str, int]],
    *,
    top: str,
    unit: Unit,
) -> tuple[list[ResultRow], str | None]:
    """상품을 합친 줄(top)과 상품 줄을 고르고 고객이 적은 값을 가린다.

    others는 top에 넣지 않은 비행사 상품이다. 뒤의 값은 next_action에 넣을 글이다.
    """
    low = low_rows(compared)
    # 비행사 상품 전체에서 둘 가운데 하나를 빼면 다른 하나를 알 수 있다.
    if others and low & {top, OTHERS}:
        low |= {top, OTHERS}

    # 순서만 봐도 가린 값의 범위를 알 수 있어, 가릴 상품은 순서에 넣지 않고 맨 뒤에 둔다.
    ranked = sorted(
        (p for p in chosen if p.code not in low),
        key=lambda p: (compared[p.code].comparison.diff, p.code),
    )
    shown = ranked[:_MAX_PRODUCTS]
    # 합계에서 보이는 상품을 빼면 나머지의 값이 나온다. 그 고객이 적으면 상품을 하나 더 가린다.
    for arm in ("A", "B"):
        unseen = [p for p in chosen if p not in shown] + (others if OTHERS in low else [])
        active = [p for p in shown if compared[p.code].customers[arm]]
        if active and _is_low(count_unseen(unseen).get(arm, 0)):
            extra = min(active, key=lambda p: (compared[p.code].customers[arm], p.code))
            shown.remove(extra)
            low.add(extra.code)

    hidden = [p for p in chosen if p.code in low]
    room = _MAX_PRODUCTS - len(shown)
    listed = shown + hidden[:room]
    keys = [top, *(p.code for p in listed), *([OTHERS] if others else [])]

    guides = [LOW_COUNT] if low & set(keys) else []
    if omitted := len(chosen) - len(listed):
        guides.append(f"상품 {omitted}개를 생략했습니다.")
        if shown:
            guides.append(f"많이 줄어든 상품부터 {len(shown)}개만 적었습니다.")
        if omitted_low := len(hidden[room:]):
            guides.append(
                f"생략한 상품 가운데 {omitted_low}개는 고객이 적어 순서에 넣지 않았습니다."
            )
    rows = [to_row(key, None if key in low else compared[key].comparison, unit) for key in keys]
    return rows, " ".join(guides) or None


def low_rows(compared: dict[str, ComparedRow]) -> set[str]:
    """한 그룹이라도 사거나 본 고객이 1~4명인 줄."""
    return {key for key, row in compared.items() if any(map(_is_low, row.customers.values()))}


def _is_low(customers: int) -> bool:
    return 0 < customers < _MIN_CUSTOMERS


def to_row(key: str, comparison: Comparison | None, unit: Unit) -> ResultRow:
    """comparison이 None이면 가린 줄이다."""
    if comparison is None:
        return ResultRow(
            row_key=key, status="low_count", values=None, unit=unit, diff=None, verdict=None
        )
    c, digits = comparison, _DIGITS[unit]
    return ResultRow(
        row_key=key,
        status="ok",
        values={
            "per_customer_a": round(c.a_value, digits),
            "per_customer_b": round(c.b_value, digits),
        },
        unit=unit,
        diff=Diff(
            value=round(c.diff, digits),
            ci_low=None if c.ci_low is None else round(c.ci_low, digits),
            ci_high=None if c.ci_high is None else round(c.ci_high, digits),
        ),
        verdict=c.verdict,
    )


def compared_result(
    query_no: int,
    as_of: datetime | None,
    conditions: ProductConditions,
    chosen: list[Product],
    rows: list[ResultRow],
    sources: list[str],
    gaps: list[Gap],
    next_action: str | None,
) -> ToolResult:
    """조회한 결과. rows가 비었으면 물은 날이 모두 빠진 것이다."""
    named = {row.row_key for row in rows} | set(conditions.product_codes or [])
    return ToolResult(
        query_no=query_no,
        status="ok" if rows else "missing",
        rows=rows,
        product_names={p.code: p.name for p in chosen if p.code in named} or None,
        shared_by_both=False,
        conditions=conditions.model_dump(mode="json") | {"product_count": len(chosen)},
        as_of=as_of,
        sources=sources,
        gaps=gaps,
        next_action=next_action if rows else _MISSING,
    )
