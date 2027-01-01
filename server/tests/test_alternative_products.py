from datetime import date
from typing import Any

import pytest
from pydantic import ValidationError
from test_tool_result import check_tool_result

from operis.contracts.alternative_products import (
    AlternativeProduct,
    AlternativeRequest,
    Confirmation,
    ProductFacts,
)
from operis.contracts.alternative_products_fakes import ALTERNATIVES_FOUND, ALTERNATIVES_NONE
from operis.contracts.tool_result import ToolResult
from operis.rules.alternative_products import judge_alternatives

ON = date(2027, 1, 27)


def check_alternatives(result: ToolResult) -> None:
    """대안 상품의 정상 결과가 지킬 것. 진짜 도구의 결과도 이것으로 본다."""
    check_tool_result(result)
    assert result.status == "ok"
    assert (result.shared_by_both, result.gaps) == (None, None)
    assert all((row.unit, row.diff, row.verdict) == (None, None, None) for row in result.rows)

    request = AlternativeRequest.model_validate(result.conditions)
    assert request.model_dump(mode="json") == result.conditions
    assert request.product_code in (result.product_names or {})

    products = [AlternativeProduct.model_validate(row.values) for row in result.rows]
    assert [product.model_dump(mode="json") for product in products] == [
        row.values for row in result.rows
    ]
    assert [product.product_code for product in products] == [row.row_key for row in result.rows]
    assert request.product_code not in {product.product_code for product in products}
    # 후보를 먼저, 3개까지 보여준다.
    excluded = [product.is_excluded for product in products]
    assert excluded == sorted(excluded) and excluded.count(False) <= 3
    if False not in excluded:
        assert "조건에 맞는 상품이 없습니다" in (result.next_action or "")


@pytest.mark.parametrize(
    "result",
    [
        ALTERNATIVES_FOUND,
        ALTERNATIVES_NONE,
        ALTERNATIVES_NONE.model_copy(update={"rows": []}),
    ],
    ids=["찾음", "뺀 상품만", "0건"],
)
def test_fakes_follow_contract(result: ToolResult) -> None:
    check_alternatives(result)


@pytest.mark.parametrize(
    "change",
    [
        {"is_excluded": True},
        {"md_confirmed": True},
        {"conditions": {"single_item": None}},
        {"conditions": {"in_stock": "unknown"}},
        {"conditions": {"in_stock": None}},
        {"reason": ""},
        {
            "md_confirmed": True,
            "is_excluded": True,
            "conditions": {
                "single_item": None,
                "same_attributes": None,
                "price_in_range": None,
                "not_denied_by_md": "fail",
            },
        },
    ],
    ids=[
        "모두 통과인데 뺌",
        "MD 확인인데 1~3을 봄",
        "1번만 안 봄",
        "미확인",
        "5번을 안 봄",
        "이유",
        "MD 확인인데 MD가 아니라고 함",
    ],
)
def test_contradicting_row_is_rejected(change: dict[str, Any]) -> None:
    values: dict[str, Any] = dict(ALTERNATIVES_FOUND.rows[0].values or {})
    if "conditions" in change:
        change = change | {"conditions": values["conditions"] | change["conditions"]}

    with pytest.raises(ValidationError):
        AlternativeProduct.model_validate(values | change)


def product(code: str, **change: Any) -> ProductFacts:
    """문제 상품과 모든 조건이 맞는 상품."""
    facts = ProductFacts(
        product_code=code,
        product_type="single",
        category_id=28,
        season_code="WINTER",
        use_code="DAILY",
        gender_code="MEN",
        unit_price=99000,
        price_differs_by_size=False,
        status="active",
        stock_by_size={"M": 3, "L": 0},
        promotion=None,
    )
    return facts._replace(**change)


PROBLEM = product("PRD-00163")


def confirmation(**change: Any) -> Confirmation:
    """MD가 후보(PRD-1)를 문제 상품 대신 쓸 수 있다고 확인한 줄."""
    line = Confirmation(
        base_code="PRD-1",
        target_code="PRD-00163",
        direction="both",
        status="confirmed",
        valid_from=date(2026, 9, 1),
        valid_to=date(2027, 2, 28),
        confirmed_on=date(2026, 12, 24),
    )
    return line._replace(**change)


def judge(
    candidate: ProductFacts, *lines: Confirmation, problem: ProductFacts = PROBLEM
) -> AlternativeProduct:
    (found,) = judge_alternatives(problem, [candidate], list(lines), ON)
    return found


def test_wobble_products_give_the_fake_result() -> None:
    others = [
        PROBLEM,
        product("PRD-00001", category_id=22, unit_price=99000),
        product("PRD-00006", unit_price=79000, stock_by_size={"L": 81, "M": 82, "XL": 52}),
        product("PRD-00036", unit_price=89000, stock_by_size={"L": 173, "M": 230, "XL": 122}),
        product("PRD-00097", unit_price=139000, stock_by_size={"L": 154, "M": 211, "XL": 132}),
        product("PRD-00110", promotion="this", stock_by_size={"L": 393, "M": 524, "XL": 269}),
        product(
            "PRD-00159",
            unit_price=129000,
            promotion="this",
            stock_by_size={"L": 381, "M": 510, "XL": 293},
        ),
    ]
    lines = [
        confirmation(base_code="PRD-00110"),
        confirmation(base_code="PRD-00163", target_code="PRD-00159", direction="one_way"),
        # 다른 상품끼리의 줄은 쓰지 않는다.
        confirmation(base_code="PRD-00159", target_code="PRD-00036", status="not_substitute"),
    ]

    found = judge_alternatives(PROBLEM, others, lines, ON)

    assert [item.model_dump(mode="json") for item in found] == [
        row.values for row in ALTERNATIVES_FOUND.rows
    ]


@pytest.mark.parametrize(
    ("change", "condition", "result", "reason"),
    [
        ({"unit_price": 128700}, "price_in_range", "pass", "가격이 30.0% 높음"),
        ({"unit_price": 69300}, "price_in_range", "pass", "가격이 30.0% 낮음"),
        ({"unit_price": 99000}, "price_in_range", "pass", "가격이 같음"),
        ({"unit_price": 128800}, "price_in_range", "fail", "가격이 30.1% 높음"),
        ({"unit_price": 69200}, "price_in_range", "fail", "가격이 30.1% 낮음"),
        ({"unit_price": None}, "price_in_range", "unknown", "가격 차이를 모름"),
        ({"product_type": None}, "single_item", "unknown", "단품인지 모름"),
        ({"season_code": None}, "same_attributes", "unknown", "시즌 값이 비어 같은지 모름"),
        ({"stock_by_size": {"M": 0, "L": 0}}, "in_stock", "fail", "모든 사이즈가 품절"),
        ({"stock_by_size": {"M": 0, "L": None}}, "in_stock", "unknown", "재고를 모름"),
        ({"stock_by_size": {"M": 1, "L": None}}, "in_stock", "pass", "재고가 있음"),
        ({"stock_by_size": {}}, "in_stock", "unknown", "재고를 모름"),
        ({"status": "discontinued"}, "in_stock", "fail", "판매 중이 아님"),
        ({"status": None}, "in_stock", "unknown", "판매 상태를 모름"),
        (
            {"status": None, "stock_by_size": {"M": None}},
            "in_stock",
            "unknown",
            "판매 상태를 모름. 재고를 모름",
        ),
        ({"promotion": "this"}, "not_in_promotion", "fail", "이번 행사 상품"),
        ({"promotion": "other"}, "not_in_promotion", "fail", "다른 행사 상품"),
    ],
)
def test_each_condition(change: dict[str, Any], condition: str, result: str, reason: str) -> None:
    found = judge(product("PRD-1", **change))

    results = found.conditions.model_dump()
    assert results.pop(condition) == result
    assert set(results.values()) == {"pass"}
    assert reason in found.reason


@pytest.mark.parametrize(
    "change",
    [
        {"product_type": "bundle"},
        {"category_id": 15},
        {"season_code": "SUMMER"},
        {"use_code": "OUTDOOR"},
        {"gender_code": "UNISEX"},
        # 빈 값이 있어도 확실히 다른 상품은 미확인이 아니다.
        {"category_id": 15, "season_code": None},
        {"season_code": None, "promotion": "other"},
    ],
)
def test_other_kinds_are_not_shown(change: dict[str, Any]) -> None:
    assert judge_alternatives(PROBLEM, [product("PRD-1", **change)], [], ON) == []


def test_empty_value_of_the_problem_product_is_unknown() -> None:
    candidate = product("PRD-1")

    no_season = judge(candidate, problem=PROBLEM._replace(season_code=None))
    assert no_season.conditions.same_attributes == "unknown"
    for price in (None, 0):
        found = judge(candidate, problem=PROBLEM._replace(unit_price=price))
        assert (found.conditions.price_in_range, found.reason) == ("unknown", "가격 차이를 모름")
    bundle = PROBLEM._replace(product_type="bundle")
    assert judge_alternatives(bundle, [candidate], [], ON) == []


@pytest.mark.parametrize(
    ("lines", "md_confirmed", "not_denied"),
    [
        ([{}], True, "pass"),
        ([{"base_code": "PRD-00163", "target_code": "PRD-1"}], True, "pass"),
        ([{"direction": "one_way"}], True, "pass"),
        (
            [{"base_code": "PRD-00163", "target_code": "PRD-1", "direction": "one_way"}],
            False,
            "pass",
        ),
        ([{"valid_to": date(2027, 1, 26)}], False, "pass"),
        ([{"valid_from": date(2027, 1, 28)}], False, "pass"),
        ([{"valid_from": ON, "valid_to": ON}], True, "pass"),
        ([{"valid_from": None, "valid_to": None}], False, "pass"),
        ([{"status": "not_substitute"}], False, "fail"),
        (
            [{"base_code": "PRD-00163", "target_code": "PRD-1", "status": "not_substitute"}],
            False,
            "fail",
        ),
        ([{"status": "not_substitute", "valid_to": date(2027, 1, 26)}], False, "pass"),
        ([{"status": "not_substitute", "valid_from": None, "valid_to": None}], False, "unknown"),
        ([{}, {"status": "not_substitute", "confirmed_on": date(2027, 1, 5)}], False, "fail"),
        ([{"confirmed_on": date(2027, 1, 5)}, {"status": "not_substitute"}], True, "pass"),
        ([{}, {"status": "not_substitute"}], False, "fail"),
        ([{"target_code": "PRD-2"}], False, "pass"),
        (
            [
                {"status": "not_substitute"},
                {"valid_from": None, "valid_to": None, "confirmed_on": date(2027, 1, 5)},
            ],
            False,
            "fail",
        ),
        (
            [
                {"base_code": "PRD-00163", "target_code": "PRD-1", "direction": "one_way"},
                {"direction": "one_way"},
            ],
            True,
            "pass",
        ),
    ],
    ids=[
        "양방향",
        "양방향 반대로 적힘",
        "단방향",
        "단방향 반대",
        "기간이 끝남",
        "기간 전",
        "기간의 첫날이자 끝날",
        "기간을 모름",
        "없음 확인",
        "없음 확인 반대로 적힘",
        "없음 확인의 기간이 끝남",
        "없음 확인의 기간을 모름",
        "나중에 없음으로 바뀜",
        "나중에 확인됨으로 바뀜",
        "같은 날 서로 다름",
        "다른 상품의 줄",
        "없음 뒤에 기간을 모르는 확인됨",
        "같은 날 단방향이 서로 반대",
    ],
)
def test_md_confirmation(lines: list[dict[str, Any]], md_confirmed: bool, not_denied: str) -> None:
    # 읽은 차례가 달라도 결과는 같다.
    for ordered in (lines, lines[::-1]):
        found = judge(product("PRD-1"), *(confirmation(**line) for line in ordered))

        assert (found.md_confirmed, found.conditions.not_denied_by_md) == (md_confirmed, not_denied)
        assert ("MD가 대체 관계 없음" in found.reason) == (not_denied != "pass")


def test_confirmed_product_skips_only_the_first_three_conditions() -> None:
    different = {"category_id": 15, "unit_price": None}

    found = judge(product("PRD-1", **different), confirmation())
    assert not found.is_excluded
    assert found.reason == "MD가 대체 상품으로 확인했고 재고가 있음. 가격 차이를 모름"

    sold_out = judge(product("PRD-1", **different, stock_by_size={"M": 0}), confirmation())
    assert (sold_out.is_excluded, sold_out.reason) == (True, "모든 사이즈가 품절")


def test_every_reason_is_given() -> None:
    found = judge(
        product(
            "PRD-1",
            unit_price=200000,
            price_differs_by_size=True,
            status="discontinued",
            promotion="other",
        )
    )

    assert found.reason == (
        "가격이 102.0% 높음. 판매 중이 아님. 다른 행사 상품. "
        "사이즈마다 가격이 달라 가장 낮은 가격으로 봄"
    )


def test_order() -> None:
    others = [
        product("PRD-8", unit_price=None),
        product("PRD-7", season_code=None, unit_price=100000),
        product("PRD-6", unit_price=140000),
        product("PRD-5", promotion="other"),
        product("PRD-4", unit_price=89000),
        product("PRD-3", unit_price=109000),
        product("PRD-2", unit_price=98000),
        product("PRD-1", unit_price=None),
    ]

    found = judge_alternatives(PROBLEM, others, [confirmation()], ON)

    # 확인됨, 가격이 가까운 후보, 뺀 상품, 미확인. 가격 차이가 같으면 번호 차례고, 모르면 맨 뒤다.
    assert [item.product_code for item in found] == [f"PRD-{n}" for n in range(1, 9)]
