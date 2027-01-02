"""단계마다 AI에게 받을 형식."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from operis.contracts.investigation_result import (
    ConfirmedIssue,
    CounterEvidence,
    Evidence,
    HypothesisStatus,
    Sentence,
    Text,
)

# stopped_early는 코드만 적는다. AI가 고르면 자료를 보지 않고 미확인으로 넘길 수 있다.
AiReason = Literal["query_failed", "missing", "low_count", "permission_denied", "query_limit"]


class _Answer(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)


class Candidate(_Answer):
    hypothesis_code: Annotated[str, Field(pattern="^[a-z_]+$")]
    label: Text
    expected: Text


class Candidates(_Answer):
    hypotheses: list[Candidate]


class JudgedHypothesis(_Answer):
    hypothesis_code: Text
    status: HypothesisStatus
    unverified_reason: AiReason | None
    evidence: Evidence
    counter_evidence: CounterEvidence
    confirmed_issues: list[ConfirmedIssue]


class Judgement(_Answer):
    hypotheses: list[JudgedHypothesis]
    wants_stop: bool


class WrittenResult(_Answer):
    sentences: Annotated[list[Sentence], Field(min_length=1)]
    open_questions: list[str]
