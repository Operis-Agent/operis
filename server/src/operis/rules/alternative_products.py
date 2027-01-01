"""대안 상품의 조건 6개. 설계는 docs/tools/alternative-products.md 2절."""

from datetime import date
from math import inf

from operis.contracts.alternative_products import (
    AlternativeProduct,
    CandidateConditions,
    ConditionResult,
    Confirmation,
    ProductFacts,
)

PRICE_RANGE = 30  # 할인 전 가격의 차이(%). 돌려 본 뒤 고칠 시작값이다
_ATTRIBUTES = {
    "category_id": "분류",
    "season_code": "시즌",
    "use_code": "용도",
    "gender_code": "대상",
}


def judge_alternatives(
    problem: ProductFacts,
    others: list[ProductFacts],
    confirmations: list[Confirmation],
    on: date,
) -> list[AlternativeProduct]:
    """problem을 대신할 후보와 보여 줄 뺀 상품. 후보, 뺀 상품, 미확인인 상품의 차례다.

    on은 기준 시각의 날짜다. 확인 기록을 읽지 못했으면 부르지 않는다. 여기서 빈 목록은
    MD가 확인한 것이 없다는 뜻이라 모두 통과한다. 후보가 3개를 넘어도 모두 준다. 보여 줄 3개를
    자르고 남은 수를 적는 것은 결과를 만드는 쪽이 한다.
    """

    def order(product: AlternativeProduct) -> tuple[bool, bool, bool, float, str]:
        gap = inf
        if problem.unit_price is not None and product.unit_price is not None:
            gap = abs(product.unit_price - problem.unit_price)
        return (
            product.is_excluded,
            not _has_fail(product),
            not product.md_confirmed,
            gap,
            product.product_code,
        )

    judged = [
        _judge(problem, other, confirmations, on)
        for other in others
        if other.product_code != problem.product_code
    ]
    return sorted(filter(_is_shown, judged), key=order)


def _has_fail(product: AlternativeProduct) -> bool:
    return "fail" in product.conditions.model_dump().values()


def _is_shown(product: AlternativeProduct) -> bool:
    """종류가 다른 상품까지 뺀 상품으로 나오지 않게 한다."""
    seen = product.conditions
    same_kind = (seen.single_item, seen.same_attributes) == ("pass", "pass")
    return product.md_confirmed or same_kind or not _has_fail(product)


def _judge(
    problem: ProductFacts, candidate: ProductFacts, confirmations: list[Confirmation], on: date
) -> AlternativeProduct:
    md_confirmed, not_denied = _md_view(problem, candidate, confirmations, on)
    single = [_same(product.product_type, "single") for product in (problem, candidate)]
    same = [_same(getattr(problem, name), getattr(candidate, name)) for name in _ATTRIBUTES]
    gap = _price_gap(problem, candidate)
    in_range = None if gap is None else abs(gap) <= PRICE_RANGE
    sellable = [_same(candidate.status, "active"), _has_stock(candidate)]
    conditions = CandidateConditions(
        single_item=None if md_confirmed else _result(single),
        same_attributes=None if md_confirmed else _result(same),
        price_in_range=None if md_confirmed else _result([in_range]),
        not_denied_by_md=not_denied,
        in_stock=_result(sellable),
        not_in_promotion="pass" if candidate.promotion is None else "fail",
    )
    return AlternativeProduct(
        product_code=candidate.product_code,
        md_confirmed=md_confirmed,
        is_excluded=bool({"fail", "unknown"} & set(conditions.model_dump().values())),
        conditions=conditions,
        reason=_reason(problem, candidate, conditions, md_confirmed),
        stock_by_size=candidate.stock_by_size,
        unit_price=candidate.unit_price,
    )


def _same(left: object, right: object) -> bool | None:
    return None if left is None or right is None else left == right


def _result(checks: list[bool | None]) -> ConditionResult:
    """하나라도 어긋나면 fail이다. 어긋난 것 없이 모르는 것(None)이 있으면 unknown이다."""
    if False in checks:
        return "fail"
    return "unknown" if None in checks else "pass"


def _has_stock(product: ProductFacts) -> bool | None:
    quantities = product.stock_by_size.values()
    if any(quantity is not None and quantity > 0 for quantity in quantities):
        return True
    return None if None in quantities or not quantities else False


def _price_gap(problem: ProductFacts, candidate: ProductFacts) -> float | None:
    """후보가 문제 상품보다 몇 % 비싼지. 싸면 음수다."""
    # 문제 상품이 0원이면 몇 % 다른지 구할 수 없다.
    if not problem.unit_price or candidate.unit_price is None:
        return None
    return (candidate.unit_price - problem.unit_price) * 100 / problem.unit_price


def _md_view(
    problem: ProductFacts, candidate: ProductFacts, confirmations: list[Confirmation], on: date
) -> tuple[bool, ConditionResult]:
    """MD가 대체 상품으로 확인했는지와 조건 4의 결과."""
    pair = {problem.product_code, candidate.product_code}

    def has_scope(line: Confirmation) -> bool:
        return line.valid_from is not None and line.valid_to is not None

    def is_usable(line: Confirmation) -> bool:
        # 단방향은 대상 상품을 사려던 고객이 기준 상품을 대신 살 수 있다는 뜻이다.
        return line.direction == "both" or line.base_code == candidate.product_code

    lines = [
        line
        for line in confirmations
        if {line.base_code, line.target_code} == pair
        and (line.valid_from is None or line.valid_from <= on)
        and (line.valid_to is None or on <= line.valid_to)
        # 범위를 모르는 '확인됨'이 앞선 '대체 관계 없음'을 가리지 않게 먼저 뺀다.
        and (line.status == "not_substitute" or has_scope(line))
    ]
    if not lines:
        return False, "pass"
    # 조건이 달라지면 있던 줄을 고치지 않고 새 줄을 더하는 문서라 가장 늦은 줄만 맞다.
    line = max(
        lines,
        key=lambda line: (line.confirmed_on, line.status == "not_substitute", is_usable(line)),
    )
    if line.status == "not_substitute":
        return False, "fail" if has_scope(line) else "unknown"
    return is_usable(line), "pass"


def _reason(
    problem: ProductFacts,
    candidate: ProductFacts,
    conditions: CandidateConditions,
    md_confirmed: bool,
) -> str:
    reasons: list[str] = []
    if conditions.single_item == "unknown":
        reasons.append("단품인지 모름")
    if conditions.same_attributes == "unknown":
        empty = [
            label
            for name, label in _ATTRIBUTES.items()
            if getattr(problem, name) is None or getattr(candidate, name) is None
        ]
        reasons.append(f"{', '.join(empty)} 값이 비어 같은지 모름")
    if conditions.price_in_range in ("fail", "unknown"):
        reasons.append(_price_text(_price_gap(problem, candidate)))
    if conditions.not_denied_by_md == "fail":
        reasons.append("MD가 대체 관계 없음으로 확인함")
    if conditions.not_denied_by_md == "unknown":
        reasons.append("MD가 대체 관계 없음으로 확인했지만 적용 범위를 모름")
    if conditions.in_stock == "fail":
        reasons.append(
            "판매 중이 아님" if _same(candidate.status, "active") is False else "모든 사이즈가 품절"
        )
    if conditions.in_stock == "unknown":
        if candidate.status is None:
            reasons.append("판매 상태를 모름")
        if _has_stock(candidate) is None:
            reasons.append("재고를 모름")
    if candidate.promotion is not None:
        reasons.append("이번 행사 상품" if candidate.promotion == "this" else "다른 행사 상품")
    if not reasons:
        reasons = [
            "MD가 대체 상품으로 확인했고 재고가 있음"
            if md_confirmed
            else "분류, 시즌, 용도, 대상이 같고 재고가 있음",
            _price_text(_price_gap(problem, candidate)),
        ]
    if problem.price_differs_by_size or candidate.price_differs_by_size:
        reasons.append("사이즈마다 가격이 달라 가장 낮은 가격으로 봄")
    return ". ".join(reasons)


def _price_text(gap: float | None) -> str:
    if gap is None:
        return "가격 차이를 모름"
    if gap == 0:
        return "가격이 같음"
    return f"가격이 {abs(gap):.1f}% {'높음' if gap > 0 else '낮음'}"
