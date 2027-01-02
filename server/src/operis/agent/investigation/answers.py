"""단계마다 AI에게 받을 형식."""

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from operis.contracts.investigation_result import (
    ConfirmedIssue,
    CounterEvidence,
    Evidence,
    HypothesisStatus,
    Sentence,
    Text,
    UnverifiedReason,
)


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
    unverified_reason: UnverifiedReason | None
    evidence: Evidence
    counter_evidence: CounterEvidence
    confirmed_issues: list[ConfirmedIssue]


class Judgement(_Answer):
    hypotheses: list[JudgedHypothesis]
    wants_stop: bool


class WrittenResult(_Answer):
    sentences: Annotated[list[Sentence], Field(min_length=1)]
    open_questions: list[str]
