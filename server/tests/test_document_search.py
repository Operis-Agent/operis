import json
from typing import Any

import pytest
from pydantic import BaseModel, ValidationError
from test_tool_result import check_tool_result

from operis.contracts.document_search import (
    ChangedCondition,
    CompanyDocument,
    DocumentConditions,
    PastCase,
    PastCaseConditions,
    PastMetric,
    SharedCondition,
)
from operis.contracts.document_search_fakes import (
    COMPANY_DOCUMENTS,
    COMPANY_DOCUMENTS_NOT_FOUND,
    PAST_CASES,
)
from operis.contracts.tool_result import ToolResult


def _check_common(result: ToolResult) -> None:
    check_tool_result(result)
    assert result.status == "ok"
    assert result.shared_by_both is None and result.product_names is None
    assert all((row.unit, row.diff, row.verdict) == (None, None, None) for row in result.rows)


def check_company_documents(result: ToolResult) -> None:
    """사내 문서의 정상 결과가 지킬 것. 진짜 도구의 결과도 이것으로 본다."""
    _check_common(result)
    conditions = DocumentConditions.model_validate(result.conditions)
    assert conditions.model_dump(mode="json") == result.conditions
    assert 1 <= len(conditions.search_texts) <= 3
    if not result.rows:
        assert "허용된다고 말하지 않는다" in (result.next_action or "")

    for row in result.rows:
        document = CompanyDocument.model_validate(row.values)
        assert document.model_dump(mode="json") == row.values
        assert row.row_key.split("/")[1] == document.version
        assert document.is_current or conditions.include_previous
        assert result.as_of is not None and document.effective_date <= result.as_of.date()


def check_past_cases(result: ToolResult) -> None:
    """과거 사례의 정상 결과가 지킬 것. 진짜 도구의 결과도 이것으로 본다."""
    _check_common(result)
    conditions = PastCaseConditions.model_validate(result.conditions)
    assert conditions.model_dump(mode="json") == result.conditions
    if not result.rows:
        assert result.next_action == "과거 사례가 없다고 답한다."

    cases = [PastCase.model_validate(row.values) for row in result.rows]
    assert [case.model_dump(mode="json") for case in cases] == [row.values for row in result.rows]
    assert [case.record_code for case in cases] == [row.row_key for row in result.rows]
    # 비슷한 사례를 먼저 보여준다.
    assert [case.is_similar for case in cases] == sorted(
        (case.is_similar for case in cases), reverse=True
    )
    for case in cases:
        shared = {condition.field for condition in case.similarities}
        assert case.is_similar == ("product_category" in shared)
        assert not shared & {condition.field for condition in case.differences}


@pytest.mark.parametrize(
    "result", [COMPANY_DOCUMENTS, COMPANY_DOCUMENTS_NOT_FOUND], ids=["찾음", "못 찾음"]
)
def test_document_fakes_follow_contract(result: ToolResult) -> None:
    check_company_documents(result)


def test_past_case_fake_follows_contract() -> None:
    check_past_cases(PAST_CASES)
    none = {"rows": [], "next_action": "과거 사례가 없다고 답한다."}
    check_past_cases(PAST_CASES.model_copy(update=none))


def test_fakes_match_documented_values() -> None:
    # document-search.md 5, 6절의 '맞는지 확인할 값'
    documents = [CompanyDocument.model_validate(row.values) for row in COMPANY_DOCUMENTS.rows]
    assert [(d.version, d.clause) for d in documents] == [("v1.3", "제7조"), ("v1.1", "6-4")]
    assert COMPANY_DOCUMENTS_NOT_FOUND.rows == []

    knit, sneakers = (PastCase.model_validate(row.values) for row in PAST_CASES.rows)
    assert (knit.record_code, knit.is_similar) == ("REC-2026-01-KNIT", True)
    assert [s.value for s in knit.similarities] == ["니트", "겨울"]
    assert (sneakers.record_code, sneakers.is_similar) == ("REC-2026-03-SNEAKERS", False)
    assert [s.value for s in sneakers.similarities] == ["홈 첫 배너"]


DOCUMENT: dict[str, Any] = {
    "doc_name": "위임전결규정",
    "clause": "제7조",
    "version": "v1.3",
    "effective_date": "2027-01-04",
    "is_current": True,
    "security_level": "일반",
    "content": "찾은 항이 속한 조의 글",
}
METRIC: dict[str, Any] = {
    "name": "promo",
    "value": 1600,
    "ci_low": 900,
    "ci_high": 2300,
    "comparable": False,
    "reason": "이번 행사가 진행 중이라 기간이 다르다.",
}
CASE: dict[str, Any] = {
    "record_code": "REC-2026-01-KNIT",
    "event_name": "2026 겨울 니트 기획전",
    "period_from": "2026-01-15",
    "period_to": "2026-01-28",
    "decision": "hold",
    "decision_reason": "전체 결제액의 차이가 뚜렷하지 않았다.",
    "metrics": [METRIC],
    "similarities": [{"field": "product_category", "value": "니트"}],
    "differences": [{"field": "discount_rate", "past": "20%", "current": "15%"}],
    "is_similar": True,
    "security_level": "대외비",
}


@pytest.mark.parametrize(
    ("model", "example"), [(CompanyDocument, DOCUMENT), (PastCase, CASE)], ids=["문서", "사례"]
)
def test_json_is_the_documented_shape(model: type[BaseModel], example: dict[str, Any]) -> None:
    assert json.loads(model.model_validate(example).model_dump_json()) == example


@pytest.mark.parametrize(
    "model",
    [
        CompanyDocument,
        DocumentConditions,
        PastCase,
        PastCaseConditions,
        PastMetric,
        SharedCondition,
        ChangedCondition,
    ],
)
def test_no_key_can_be_left_out(model: type[BaseModel]) -> None:
    assert all(field.is_required() for field in model.model_fields.values())


@pytest.mark.parametrize(
    "change",
    [
        {"event_name": None, "period_from": None, "period_to": None, "decision_reason": None},
        {"metrics": [], "similarities": [], "differences": [], "is_similar": False},
        {"metrics": [METRIC | {"comparable": True, "reason": None}]},
        {"metrics": [METRIC | {"ci_low": None, "ci_high": None}]},
        {"나중에 더한 칸": 1},
    ],
    ids=["기록에 없는 값", "빈 목록", "견줄 수 있음", "신뢰구간 없음", "모르는 칸"],
)
def test_allowed_past_cases(change: dict[str, Any]) -> None:
    PastCase.model_validate(CASE | change)


@pytest.mark.parametrize(
    ("model", "values", "message"),
    [
        (CompanyDocument, DOCUMENT | {"content": ""}, "at least 1 character"),
        (CompanyDocument, DOCUMENT | {"effective_date": None}, "valid date"),
        (CompanyDocument, DOCUMENT | {"security_level": "비밀"}, "일반"),
        (PastCase, CASE | {"decision": "보류"}, "hold"),
        (PastMetric, METRIC | {"name": "total"}, "non_promo"),
        (PastMetric, METRIC | {"reason": None}, "reason은"),
        (PastMetric, METRIC | {"comparable": True}, "reason은"),
        (PastMetric, METRIC | {"ci_low": None}, "함께 비운다"),
        (SharedCondition, {"field": "product_group", "value": "니트"}, "product_category"),
    ],
)
def test_broken_values_are_refused(
    model: type[BaseModel], values: dict[str, Any], message: str
) -> None:
    with pytest.raises(ValidationError, match=message):
        model.model_validate(values)
