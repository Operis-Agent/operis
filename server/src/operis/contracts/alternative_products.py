"""계약 7. 대안 상품에 넣는 값과 한 줄의 values. 칸의 뜻은 docs/tools/alternative-products.md 4절.

바깥 틀은 계약 1의 ToolResult다. 줄에 넣을 때는 model_dump(mode="json")으로 바꾸고, 읽을 때는
AlternativeProduct.model_validate(row.values)로 되돌린다.
"""

from datetime import date
from typing import Annotated, Literal, NamedTuple, Self

from pydantic import Field, model_validator

from operis.contracts.tool_result import _Contract

Text = Annotated[str, Field(min_length=1)]
ProblemType = Literal["stockout", "price_error", "asked"]
ConditionResult = Literal["pass", "fail", "unknown"]


class AlternativeRequest(_Contract):
    product_code: Text
    problem_type: ProblemType


class CandidateConditions(_Contract):
    """조건 1~6의 결과. None은 보지 않은 조건이고, MD가 확인한 상품의 1~3번만 그렇다."""

    single_item: ConditionResult | None
    same_attributes: ConditionResult | None
    price_in_range: ConditionResult | None
    not_denied_by_md: ConditionResult
    in_stock: ConditionResult
    not_in_promotion: ConditionResult


class AlternativeProduct(_Contract):
    """후보이거나 뺀 상품 하나. 줄의 row_key는 product_code다."""

    product_code: Text
    md_confirmed: bool
    is_excluded: bool
    conditions: CandidateConditions
    reason: Text
    stock_by_size: dict[str, int | None]  # 재고 기록이 없는 사이즈만 None이다
    unit_price: int | None

    @model_validator(mode="after")
    def _check(self) -> Self:
        seen = self.conditions
        first_three = (seen.single_item, seen.same_attributes, seen.price_in_range)
        if {result is None for result in first_three} != {self.md_confirmed}:
            raise ValueError("조건 1~3은 MD가 확인한 상품에서만, 그때는 모두 비운다")
        if self.md_confirmed and seen.not_denied_by_md != "pass":
            raise ValueError("MD가 대체 상품으로 확인했으면 조건 4는 pass다")
        failed = {"fail", "unknown"} & set(seen.model_dump().values())
        if self.is_excluded != bool(failed):
            raise ValueError("fail이나 unknown이 있으면 빼고, 없으면 빼지 않는다")
        return self


class ProductFacts(NamedTuple):
    """조건을 가릴 상품 하나의 값. data_access가 읽어 rules에 넘긴다."""

    product_code: str
    product_type: str | None
    category_id: int | None
    season_code: str | None
    use_code: str | None
    gender_code: str | None
    unit_price: int | None  # 할인 전 가격. 사이즈마다 다르면 가장 낮은 값
    price_differs_by_size: bool
    status: str | None
    stock_by_size: dict[str, int | None]
    promotion: Literal["this", "other"] | None  # 진행 중이거나 예정된 행사. None은 없음이다


class Confirmation(NamedTuple):
    """「대체 상품 확인 기록」의 한 줄. 표에는 옛 판도 남아 있으므로 가장 새 판의 줄만 넘긴다.

    칸의 뜻은 docs/infra-api/operis-database.md 3-2절.
    """

    base_code: str
    target_code: str
    direction: Literal["both", "one_way"] | None
    status: Literal["confirmed", "not_substitute"]
    valid_from: date | None
    valid_to: date | None
    confirmed_on: date
