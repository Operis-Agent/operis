from typing import Any

import pytest
from pydantic import BaseModel, ValidationError

from operis.contracts.investigation_result import (
    FAILED,
    CounterEvidence,
    Hypothesis,
    Investigation,
    InvestigationQuery,
    InvestigationResult,
    Sentence,
)
from operis.contracts.investigation_result_fakes import (
    EXPOSURE_DROP,
    INVESTIGATION,
    QUERIES,
    RESULT,
)

# state.md 2절의 예시
HYPOTHESIS: dict[str, Any] = {
    "hypothesis_code": "exposure_drop",
    "label": "볼 기회 감소",
    "expected": "A에서만 홈 배너 유입이 줄었을 것",
    "status": "kept",
    "unverified_reason": None,
    "evidence": {
        "refs": [
            {"query_no": 3, "row_key": "home_banner"},
            {"query_no": 3, "row_key": "PRD-00163"},
        ],
        "note": "홈 배너 유입 A 0.021, B 0.213",
    },
    "counter_evidence": {
        "result": "not_found",
        "refs": [{"query_no": 3, "row_key": "home_banner"}],
        "note": "조회가 두 그룹에서 비슷하다는 결과는 없었다.",
    },
    "confirmed_issues": [],
}


def test_hypothesis_is_the_documented_shape() -> None:
    # 예시는 상품 줄을 하나만 적었다.
    evidence = EXPOSURE_DROP.evidence
    shorter = EXPOSURE_DROP.model_copy(
        update={"evidence": evidence.model_copy(update={"refs": evidence.refs[:2]})}
    )
    assert shorter.model_dump(mode="json") == HYPOTHESIS


def test_fake_survives_json_and_points_to_real_rows() -> None:
    assert Investigation.model_validate_json(INVESTIGATION.model_dump_json()) == INVESTIGATION

    rows = {(q.seq_no, row.row_key) for q in QUERIES for row in q.result.rows}
    rows |= {(q.seq_no, None) for q in QUERIES if not q.result.rows}
    refs = [ref for each in RESULT.hypotheses for ref in each.evidence.refs]
    refs += [ref for each in RESULT.sentences or [] for ref in each.refs]
    assert {(ref.query_no, ref.row_key) for ref in refs} <= rows


@pytest.mark.parametrize("model", [Hypothesis, Sentence, InvestigationResult, InvestigationQuery])
def test_no_key_can_be_left_out(model: type[BaseModel]) -> None:
    assert all(field.is_required() for field in model.model_fields.values())


@pytest.mark.parametrize(
    ("model", "values", "message"),
    [
        (Hypothesis, HYPOTHESIS | {"unverified_reason": "missing"}, "unverified일 때만"),
        (
            CounterEvidence,
            HYPOTHESIS["counter_evidence"] | {"result": "not_checked"},
            "refs를 비운다",
        ),
        (InvestigationResult, RESULT.model_dump() | {"stop_reason": "failed"}, "결론을 비운다"),
        (InvestigationResult, FAILED.model_dump() | {"stop_reason": "explained"}, "끝난 조사에는"),
        (InvestigationResult, RESULT.model_dump() | {"sentences": []}, "None으로 둔다"),
        (InvestigationResult, RESULT.model_dump() | {"open_questions": [" "]}, "at least 1"),
        (InvestigationResult, FAILED.model_dump() | {"confidential_docs": ["가"]}, "결론을 비운다"),
        (InvestigationResult, RESULT.model_dump() | {"hypotheses": [HYPOTHESIS] * 2}, "겹친다"),
        (InvestigationQuery, QUERIES[0].model_dump() | {"seq_no": 9}, "query_no"),
        (Investigation, INVESTIGATION.model_dump() | {"result": None}, "함께 비운다"),
    ],
)
def test_broken_values_are_refused(
    model: type[BaseModel], values: dict[str, Any], message: str
) -> None:
    with pytest.raises(ValidationError, match=message):
        model.model_validate(values)


def test_open_question_is_kept_in_one_line() -> None:
    values = RESULT.model_dump() | {"open_questions": ["25일의 유입을\n 모름"]}
    assert InvestigationResult.model_validate(values).open_questions == ["25일의 유입을 모름"]


def test_finished_without_sentences_is_allowed() -> None:
    values = RESULT.model_dump() | {"sentences": None}
    assert InvestigationResult.model_validate(values).sentences is None
