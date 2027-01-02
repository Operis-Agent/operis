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


class FailureRecord(_Contract):
    """걸린 것 한 줄. 칸은 answer_check_failures와 같다(docs/infra-api/operis-database.md 3-2절)."""

    run_id: int
    round: Literal[1, 2]  # 1은 첫 검사, 2는 고친 뒤의 검사
    sentence_index: int | None  # 2번째 검사에서도 처음 받은 답의 번호다
    sentence_text: Text | None
    check_name: CheckName
    reason: Text
    chosen_action: FixAction | None  # None은 코드가 뺐다
    fixed_text: Text | None  # None은 뺐다

    @model_validator(mode="after")
    def _check(self) -> Self:
        if (self.sentence_index is None) != (self.sentence_text is None):
            raise ValueError("문장의 번호와 글은 함께 비운다")
        return self


class AnswerFixResult(_Contract):
    """고친 결과. fixed가 아니면 답을 보여 주지 않는다.

    requery이면 부른 쪽이 그 문장들의 자료를 조회한 뒤 다시 부른다.
    """

    result: Literal["fixed", "requery", "blocked", "not_checked"]
    # 받은 문장과 차례와 개수가 같다. 뺀 문장의 자리는 None이다.
    sentences: list[Sentence | None] | None = None
    requery: list[int] = Field(default_factory=list)
    records: list[FailureRecord] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check(self) -> Self:
        if (self.result == "fixed") != (self.sentences is not None):
            raise ValueError("sentences는 fixed일 때만, fixed면 반드시 적는다")
        if (self.result == "requery") != bool(self.requery):
            raise ValueError("requery에는 다시 조회할 문장이 한 개 이상 있다")
        return self
