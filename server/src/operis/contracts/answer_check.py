"""계약 4. 답변 검사에 넣는 값과 돌려주는 값. 칸의 뜻은 docs/tools/answer-check.md 1절."""

from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from operis.contracts.document_search import AskerRole
from operis.contracts.investigation_request import InvestigationReceipt
from operis.contracts.investigation_result import Sentence
from operis.contracts.tool_result import ToolResult, _Contract

Text = Annotated[str, Field(min_length=1)]
RecordedReason = Literal["query_limit", "stopped_early"]
CheckName = Literal[
    "number_mismatch",
    "no_evidence",
    "shared_event",
    "unsupported_permission",
    "confidential",
    "overclaim",
]
FixAction = Literal["requery", "soften", "mark_unverified"]


class AnswerCheckRequest(_Contract):
    sentences: list[Sentence] = Field(min_length=1)
    # '조사 부탁하기'의 접수 결과도 query_no로 근거가 된다(계약 6).
    queries: list[ToolResult | InvestigationReceipt]
    recorded_reasons: list[RecordedReason] | None  # None은 다시 조회하지 않는 곳이다
    asker_role: AskerRole | None  # None은 원인 조사다

    @model_validator(mode="after")
    def _check(self) -> Self:
        if len({query.query_no for query in self.queries}) != len(self.queries):
            raise ValueError("query_no가 겹친다")
        return self


class Failure(_Contract):
    """걸린 문장 하나. actions가 []이면 AI가 고르지 않고 코드가 뺀다."""

    sentence_index: int | None = Field(ge=0)
    check: CheckName
    reason: Text
    actions: list[FixAction]

    @model_validator(mode="after")
    def _check(self) -> Self:
        if (self.sentence_index is None) != (self.check == "confidential"):
            raise ValueError("답 전체가 걸리는 것은 confidential뿐이다")
        if self.check == "confidential" and self.actions:
            raise ValueError("confidential은 고치지 않고 바로 뺀다")
        return self


class AnswerCheckResult(_Contract):
    result: Literal["pass", "fail", "not_checked"]
    failures: list[Failure] | None  # None은 검사하지 못해 모름이다

    @model_validator(mode="after")
    def _check(self) -> Self:
        allowed = {
            "pass": self.failures == [],
            "fail": bool(self.failures),
            "not_checked": self.failures is None,
        }
        if not allowed[self.result]:
            raise ValueError("pass면 [], fail이면 한 줄 이상, not_checked면 None이다")
        found = [(failure.sentence_index, failure.check) for failure in self.failures or []]
        if len(set(found)) != len(found):
            raise ValueError("한 문장이 같은 검사에 두 번 걸렸다")
        return self
