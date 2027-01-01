"""계약 7의 가짜 결과. 1.26의 원인 조사가 품절된 상품의 대안을 찾았을 때다.

값은 시연 DB(posong_demo_wobble)를 기준 시각 1.27 7시로 읽은 것이라 진짜 도구도 같은 값을 내야 한다.
조회 번호는 계약 1과 계약 5의 가짜 결과(1~6)와 겹치지 않게 7부터 매겼다.
"""

from datetime import datetime

from operis.contracts.alternative_products import (
    AlternativeProduct,
    AlternativeRequest,
    CandidateConditions,
)
from operis.contracts.tool_result import KST, ResultRow, ToolResult

_NAMES = {
    "PRD-00006": "디어맨션 램스울 크루넥 니트",
    "PRD-00036": "타일러웍스 메리노 터틀넥 니트",
    "PRD-00097": "헨더필드 메리노 터틀넥 니트",
    "PRD-00110": "스틸웨이브 메리노 터틀넥 니트",
    "PRD-00159": "노던레인 메리노 터틀넥 니트",
    "PRD-00163": "디어맨션 메리노 터틀넥 니트",
}
_PASSED = CandidateConditions(
    single_item="pass",
    same_attributes="pass",
    price_in_range="pass",
    not_denied_by_md="pass",
    in_stock="pass",
    not_in_promotion="pass",
)


def _result(
    query_no: int, products: list[AlternativeProduct], next_action: str | None = None
) -> ToolResult:
    request = AlternativeRequest(product_code="PRD-00163", problem_type="stockout")
    codes = [request.product_code, *(product.product_code for product in products)]
    return ToolResult(
        query_no=query_no,
        status="ok",
        rows=[
            ResultRow(
                row_key=product.product_code,
                status="ok",
                values=product.model_dump(mode="json"),
                unit=None,
                diff=None,
                verdict=None,
            )
            for product in products
        ],
        product_names={code: _NAMES[code] for code in codes},
        shared_by_both=None,
        conditions=request.model_dump(mode="json"),
        as_of=datetime(2027, 1, 27, 7, tzinfo=KST),
        sources=[
            "catalog.products",
            "catalog.sku_prices",
            "experiment.asof_inventories",
            "experiment.substitute_confirmations",
            "marketing.promotions",
            "marketing.promotion_products",
            "experiment.asof_promotion_status",
        ],
        gaps=None,
        next_action=next_action,
    )


_CANDIDATES = [
    AlternativeProduct(
        product_code="PRD-00036",
        md_confirmed=False,
        is_excluded=False,
        conditions=_PASSED,
        reason="분류, 시즌, 용도, 대상이 같고 재고가 있음. 가격이 10.1% 낮음",
        stock_by_size={"L": 173, "M": 230, "XL": 122},
        unit_price=89000,
    ),
    AlternativeProduct(
        product_code="PRD-00006",
        md_confirmed=False,
        is_excluded=False,
        conditions=_PASSED,
        reason="분류, 시즌, 용도, 대상이 같고 재고가 있음. 가격이 20.2% 낮음",
        stock_by_size={"L": 81, "M": 82, "XL": 52},
        unit_price=79000,
    ),
]
_EXCLUDED = [
    # MD가 확인한 상품이라 조건 1~3은 보지 않는다.
    AlternativeProduct(
        product_code="PRD-00110",
        md_confirmed=True,
        is_excluded=True,
        conditions=_PASSED.model_copy(
            update={
                "single_item": None,
                "same_attributes": None,
                "price_in_range": None,
                "not_in_promotion": "fail",
            }
        ),
        reason="이번 행사 상품",
        stock_by_size={"L": 393, "M": 524, "XL": 269},
        unit_price=99000,
    ),
    AlternativeProduct(
        product_code="PRD-00159",
        md_confirmed=False,
        is_excluded=True,
        conditions=_PASSED.model_copy(
            update={"price_in_range": "fail", "not_in_promotion": "fail"}
        ),
        reason="가격이 30.3% 높음. 이번 행사 상품",
        stock_by_size={"L": 381, "M": 510, "XL": 293},
        unit_price=129000,
    ),
    AlternativeProduct(
        product_code="PRD-00097",
        md_confirmed=False,
        is_excluded=True,
        conditions=_PASSED.model_copy(update={"price_in_range": "fail"}),
        reason="가격이 40.4% 높음",
        stock_by_size={"L": 154, "M": 211, "XL": 132},
        unit_price=139000,
    ),
]

# 후보 2개와 뺀 상품 3개
ALTERNATIVES_FOUND = _result(7, [*_CANDIDATES, *_EXCLUDED])

# 후보가 없을 때. 위의 후보 두 개가 없는 것으로 꾸몄다. 뺀 상품도 없으면 rows가 []다.
ALTERNATIVES_NONE = _result(
    8, _EXCLUDED, "조건에 맞는 상품이 없습니다. 조건을 느슨하게 바꾸지 말고 없다고 답하세요."
)
