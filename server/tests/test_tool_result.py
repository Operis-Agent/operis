import json
from datetime import UTC, datetime
from math import nan
from typing import Any

import pytest
from pydantic import BaseModel, ValidationError

from operis.contracts.tool_result import Diff, Gap, ProductConditions, ResultRow, ToolResult
from operis.contracts.tool_result_fakes import (
    OTHER_PROMOTIONS_BOOTS,
    OTHER_PROMOTIONS_NONE,
    PRICE_CHANGES_NONE,
    PRICE_CHANGES_PLANNED,
    PRICE_CHANGES_RAISED,
    PRODUCT_SALES_COMPARISON,
    PRODUCT_SALES_NON_PROMO,
    PRODUCT_VIEWS_HOME_BANNER,
    STOCK_NON_PROMO,
    STOCK_SOLD_OUT,
)


def check_tool_result(result: ToolResult) -> None:
    """모든 도구의 결과가 지킬 것 가운데 형식만으로 막지 못하는 것."""
    text = result.model_dump_json()
    assert ToolResult.model_validate_json(text) == result
    assert not any(word in text for word in ("customer_id", "customer_code", "CUS-"))

    codes = {row.row_key for row in result.rows if row.row_key.startswith("PRD-")}
    assert codes <= set(result.product_names or {})

    for row in result.rows:
        if row.diff is not None and row.diff.ci_low is not None and row.diff.ci_high is not None:
            assert row.diff.ci_low <= row.diff.value <= row.diff.ci_high
            assert (row.verdict == "decreased") == (row.diff.ci_high < 0)
            assert (row.verdict == "increased") == (row.diff.ci_low > 0)


def check_conditions(result: ToolResult) -> ProductConditions:
    """상품과 날짜로 좁히는 도구의 정상 결과에 적힌 조건이 지킬 것."""
    conditions = ProductConditions.model_validate(result.conditions)
    assert conditions.model_dump(mode="json") == result.conditions
    assert set(conditions.product_codes or []) <= set(result.product_names or {})
    return conditions


def check_compared_products(result: ToolResult) -> None:
    """상품별 결제액과 상세 조회의 정상 결과가 더 지킬 것. 진짜 도구의 결과도 이것으로 본다."""
    check_tool_result(result)
    assert result.shared_by_both is False

    conditions = check_conditions(result)

    products = [row for row in result.rows if row.row_key.startswith("PRD-")]
    assert conditions.product_count is not None and len(products) <= 10
    omitted = conditions.product_count - len(products)
    if products and omitted:
        assert f"{omitted}개" in (result.next_action or "")
    diffs = [row.diff.value for row in products if row.diff is not None]
    assert diffs == sorted(diffs)
    # 가린 상품이 보이는 상품 사이에 있으면 자리만 보고 값을 짐작할 수 있다.
    statuses = [row.status for row in products]
    assert statuses == sorted(statuses, reverse=True)

    for row in result.rows:
        if row.status == "low_count":
            continue
        assert row.values is not None and row.diff is not None
        assert set(row.values) == {"per_customer_a", "per_customer_b"}
        a, b = row.values["per_customer_a"], row.values["per_customer_b"]
        assert isinstance(a, int | float) and isinstance(b, int | float)
        # 세 값을 따로 반올림하므로 마지막 자리는 다를 수 있다.
        assert row.diff.value == pytest.approx(a - b, abs=0.011 if row.unit == "원" else 0.000011)


def check_stock(result: ToolResult) -> None:
    """재고와 품절의 정상 결과가 더 지킬 것. 진짜 도구의 결과도 이것으로 본다."""
    check_tool_result(result)
    assert result.shared_by_both is True and result.gaps is None

    conditions = check_conditions(result)
    assert conditions.product_count is not None and len(result.rows) <= 10
    if omitted := conditions.product_count - len(result.rows):
        assert f"{omitted}개를 생략" in (result.next_action or "")

    for row in result.rows:
        assert (row.unit, row.diff, row.verdict) == ("개", None, None)
        assert row.values is not None and set(row.values) == {"stockouts", "stock_by_size"}
        stockouts, sizes = row.values["stockouts"], row.values["stock_by_size"]
        assert isinstance(sizes, dict)
        # 모르는 상품을 품절이 없었다고 하지 않고, 모른다는 것을 글로도 알린다.
        if stockouts is None:
            assert None in sizes.values() or not sizes
            assert row.row_key in (result.next_action or "")
            continue
        assert isinstance(stockouts, list)
        if not stockouts:
            assert None not in sizes.values() and sizes
        for stockout in stockouts:
            assert isinstance(stockout, dict)
            assert set(stockout) == {"color_code", "size_code", "started_at", "ended_at"}
            assert str(stockout["started_at"]).endswith("+09:00")
            assert stockout["size_code"] in sizes


@pytest.mark.parametrize("result", [STOCK_NON_PROMO, STOCK_SOLD_OUT], ids=["품절 없음", "품절"])
def test_stock_fakes_follow_contract(result: ToolResult) -> None:
    check_stock(result)


def check_other_promotions(result: ToolResult) -> None:
    """다른 행사의 정상 결과가 더 지킬 것. 진짜 도구의 결과도 이것으로 본다."""
    check_tool_result(result)
    assert result.shared_by_both is True and result.gaps is None

    conditions = check_conditions(result)
    assert conditions.product_count is not None
    if not result.rows:
        assert f"{conditions.product_count}개는" in (result.next_action or "")

    for row in result.rows:
        assert row.row_key.startswith("PRM-")
        assert (row.unit, row.diff, row.verdict) == (None, None, None)
        assert row.values is not None
        assert set(row.values) == {"promotion_name", "starts_at", "ends_at", "product_codes"}
        codes = row.values["product_codes"]
        assert isinstance(codes, list) and 1 <= len(codes) <= 10
        assert {str(code) for code in codes} <= set(result.product_names or {})
        assert str(row.values["starts_at"]).endswith("+09:00")
        assert str(row.values["ends_at"]).endswith("+09:00")


@pytest.mark.parametrize(
    "result", [OTHER_PROMOTIONS_NONE, OTHER_PROMOTIONS_BOOTS], ids=["없음", "부츠"]
)
def test_other_promotions_fakes_follow_contract(result: ToolResult) -> None:
    check_other_promotions(result)


def check_price_changes(result: ToolResult) -> None:
    """가격 변경의 정상 결과가 더 지킬 것. 진짜 도구의 결과도 이것으로 본다."""
    check_tool_result(result)
    assert result.shared_by_both is True and result.gaps is None

    conditions = check_conditions(result)
    assert conditions.product_count is not None and len(result.rows) <= 10
    if not result.rows:
        assert f"{conditions.product_count}개는" in (result.next_action or "")

    for row in result.rows:
        assert (row.unit, row.diff, row.verdict) == (None, None, None)
        assert row.values is not None
        prices, discounts = row.values["unit_price_changes"], row.values["discount_changes"]
        assert set(row.values) == {
            "unit_price",
            "discount_rate",
            "unit_price_changes",
            "discount_changes",
        }
        assert isinstance(prices, list) and isinstance(discounts, list)
        assert prices or discounts
        for change in [*prices, *discounts]:
            assert isinstance(change, dict) and change["before"] != change["after"]
            changed_at = datetime.fromisoformat(str(change["changed_at"]))
            assert str(change["changed_at"]).endswith("+09:00")
            assert conditions.period_from <= changed_at.date() <= conditions.period_to
            assert result.as_of is not None and changed_at <= result.as_of
        for change in prices:
            assert isinstance(change, dict)
            assert set(change) == {"changed_at", "before", "after", "options"}
            assert isinstance(change["options"], list) and change["options"]
            for option in change["options"]:
                assert isinstance(option, dict) and set(option) == {"color_code", "size_code"}
        for change in discounts:
            assert isinstance(change, dict)
            assert set(change) == {"changed_at", "before", "after", "is_planned"}


@pytest.mark.parametrize(
    "result",
    [PRICE_CHANGES_NONE, PRICE_CHANGES_PLANNED, PRICE_CHANGES_RAISED],
    ids=["없음", "정해진 할인", "가격 인상"],
)
def test_price_changes_fakes_follow_contract(result: ToolResult) -> None:
    check_price_changes(result)


@pytest.mark.parametrize(
    "result",
    [PRODUCT_SALES_NON_PROMO, PRODUCT_SALES_COMPARISON, PRODUCT_VIEWS_HOME_BANNER],
    ids=["결제액 비행사", "결제액 비교", "조회 홈 배너"],
)
def test_fakes_follow_contract(result: ToolResult) -> None:
    check_compared_products(result)


def test_fakes_match_documented_values() -> None:
    # tools.md 3-1의 -1,371원(-1,701~-1,041)과 3-2의 A 0.021 / B 0.213.
    sales = PRODUCT_SALES_COMPARISON.model_dump()["rows"][0]["diff"]
    views = PRODUCT_VIEWS_HOME_BANNER.model_dump()["rows"][0]["values"]

    assert sales == pytest.approx({"value": -1371, "ci_low": -1701, "ci_high": -1041}, abs=0.5)
    assert views == pytest.approx({"per_customer_a": 0.021, "per_customer_b": 0.213}, abs=0.0005)


ROW: dict[str, Any] = {
    "row_key": "home_banner",
    "status": "ok",
    "values": {"per_customer_a": 0.021, "per_customer_b": 0.213},
    "unit": "회",
    "diff": {"value": -0.192, "ci_low": -0.201, "ci_high": -0.182},
    "verdict": "decreased",
}
HIDDEN: dict[str, Any] = ROW | {
    "status": "low_count",
    "values": None,
    "diff": None,
    "verdict": None,
}
RESULT: dict[str, Any] = {
    "query_no": 2,
    "status": "ok",
    "rows": [ROW],
    "product_names": {"PRD-00036": "타일러웍스 메리노 터틀넥"},
    "shared_by_both": False,
    "conditions": {"product_codes": ["PRD-00036"]},
    "as_of": "2027-01-28T09:00:00+09:00",
    "sources": ["experiment.customer_events"],
    "gaps": [
        {"from": "2027-01-25T13:00:00+09:00", "to": "2027-01-25T16:30:00+09:00", "arm": "both"}
    ],
    "next_action": None,
}


def test_json_is_the_documented_shape() -> None:
    # tools.md 1절의 예시. 읽었다가 다시 내보내도 칸 이름과 시각이 그대로다.
    assert json.loads(ToolResult.model_validate(RESULT).model_dump_json()) == RESULT


def test_times_are_written_in_korean_time() -> None:
    result = ToolResult.model_validate(RESULT | {"as_of": datetime(2027, 1, 28, tzinfo=UTC)})

    assert result.model_dump(mode="json")["as_of"] == "2027-01-28T09:00:00+09:00"


@pytest.mark.parametrize("model", [ToolResult, ResultRow, Diff, Gap])
def test_no_key_can_be_left_out(model: type[BaseModel]) -> None:
    assert all(field.is_required() for field in model.model_fields.values())


@pytest.mark.parametrize(
    "change",
    [
        {"rows": [HIDDEN], "next_action": "고객이 너무 적어 비웠습니다."},
        {"rows": [], "next_action": "가격 변경이 없습니다."},
        {"rows": [], "status": "missing", "next_action": "기록이 빠져 값을 모릅니다."},
        {"rows": [], "status": "query_failed", "gaps": None, "as_of": None, "next_action": "실패"},
        {"rows": [ROW | {"diff": None, "verdict": None}]},
        {"나중에 더한 칸": 1},
    ],
    ids=["가린 줄", "0건", "누락", "조회 실패", "비교하지 않는 도구", "모르는 칸"],
)
def test_allowed(change: dict[str, Any]) -> None:
    ToolResult.model_validate(RESULT | change)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"status": "query_failed", "next_action": "실패"}, "ok가 아니면 rows를 비운다"),
        (
            {"status": "missing", "rows": [], "gaps": [], "next_action": "모름"},
            "빠진 구간을 적는다",
        ),
        ({"rows": [ROW, ROW]}, "row_key가 겹친다"),
        ({"rows": []}, "next_action을 적는다"),
        ({"rows": [HIDDEN]}, "next_action을 적는다"),
        ({"rows": [ROW | {"values": None}]}, "low_count인 줄에서만 비운다"),
        ({"rows": [ROW | {"status": "low_count"}]}, "low_count인 줄에서만 비운다"),
        ({"rows": [HIDDEN | {"diff": ROW["diff"]}]}, "diff를 주지 않는다"),
        ({"rows": [ROW | {"verdict": None}]}, "verdict는"),
        ({"rows": [ROW | {"diff": None}]}, "verdict는"),
        ({"rows": [ROW | {"diff": ROW["diff"] | {"ci_low": None}}]}, "함께 비운다"),
        ({"query_no": 0}, "greater than or equal to 1"),
        ({"as_of": "2027-01-28T09:00:00"}, "timezone"),
        ({"as_of": None}, "as_of는"),
        ({"rows": [ROW | {"diff": ROW["diff"] | {"value": nan}}]}, "finite number"),
        ({"rows": [ROW | {"values": {"per_customer_a": nan}}]}, "finite number"),
    ],
)
def test_broken_results_are_refused(change: dict[str, Any], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        ToolResult.model_validate(RESULT | change)
