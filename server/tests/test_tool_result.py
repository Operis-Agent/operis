import json
from datetime import UTC, datetime
from typing import Any

import pytest
from pydantic import ValidationError

from operis.contracts.tool_result import ProductConditions, ToolResult
from operis.contracts.tool_result_fakes import (
    PRODUCT_SALES_COMPARISON,
    PRODUCT_SALES_NON_PROMO,
    PRODUCT_VIEWS_HOME_BANNER,
)


def check_compared_products(result: ToolResult) -> None:
    """상품별 결제액과 상세 조회의 정상 결과가 지킬 것. 진짜 도구의 결과도 이것으로 본다."""
    text = result.model_dump_json()
    assert ToolResult.model_validate_json(text) == result
    assert "customer_id" not in text and "customer_code" not in text

    conditions = ProductConditions.model_validate(result.conditions)
    assert conditions.model_dump(mode="json") == result.conditions
    assert conditions.product_count is not None
    assert result.shared_by_both is False

    products = [row for row in result.rows if row.row_key.startswith("PRD-")]
    assert len(products) <= 10
    shown = {row.row_key for row in products} | set(conditions.product_codes or [])
    assert set(result.product_names or {}) == shown

    for row in result.rows:
        if row.status == "low_count":
            continue
        assert row.values is not None and row.diff is not None
        assert set(row.values) == {"per_customer_a", "per_customer_b"}
        a, b = row.values["per_customer_a"], row.values["per_customer_b"]
        assert isinstance(a, int | float) and isinstance(b, int | float)
        # 세 값을 따로 반올림하므로 마지막 자리는 다를 수 있다.
        assert row.diff.value == pytest.approx(a - b, abs=0.011 if row.unit == "원" else 0.000011)
        if row.diff.ci_low is not None and row.diff.ci_high is not None:
            assert row.diff.ci_low <= row.diff.value <= row.diff.ci_high
            assert (row.verdict == "decreased") == (row.diff.ci_high < 0)
            assert (row.verdict == "increased") == (row.diff.ci_low > 0)

    diffs = [row.diff.value for row in products if row.diff is not None]
    assert diffs == sorted(diffs)


@pytest.mark.parametrize(
    "result",
    [PRODUCT_SALES_NON_PROMO, PRODUCT_SALES_COMPARISON, PRODUCT_VIEWS_HOME_BANNER],
    ids=["결제액 비행사", "결제액 비교", "조회 홈 배너"],
)
def test_fakes_follow_contract(result: ToolResult) -> None:
    check_compared_products(result)


def test_fakes_match_documented_values() -> None:
    # tools.md 3-1의 -1,371원(-1,701~-1,041)과 3-2의 A 0.021 / B 0.213.
    sales, views = PRODUCT_SALES_COMPARISON.rows[0], PRODUCT_VIEWS_HOME_BANNER.rows[0]

    assert sales.diff is not None and sales.diff.ci_low is not None
    assert sales.diff.ci_high is not None and views.values is not None
    assert [round(x) for x in (sales.diff.value, sales.diff.ci_low, sales.diff.ci_high)] == [
        -1371,
        -1701,
        -1041,
    ]
    assert views.values == pytest.approx(
        {"per_customer_a": 0.021, "per_customer_b": 0.213}, abs=0.0005
    )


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


@pytest.mark.parametrize("key", RESULT)
def test_no_key_can_be_left_out(key: str) -> None:
    with pytest.raises(ValidationError, match="Field required"):
        ToolResult.model_validate({k: v for k, v in RESULT.items() if k != key})


@pytest.mark.parametrize("key", ROW)
def test_no_row_key_can_be_left_out(key: str) -> None:
    row = {k: v for k, v in ROW.items() if k != key}
    with pytest.raises(ValidationError, match="Field required"):
        ToolResult.model_validate(RESULT | {"rows": [row]})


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
    ],
)
def test_broken_results_are_refused(change: dict[str, Any], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        ToolResult.model_validate(RESULT | change)
