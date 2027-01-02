"""계약 3. 저장된 조사. 칸의 뜻은 docs/investigation/state.md 2, 3절."""

from typing import Annotated, Literal, Self

from pydantic import BeforeValidator, Field, JsonValue, model_validator

from operis.contracts.tool_result import KstDatetime, ToolResult, _Contract

Text = Annotated[str, Field(min_length=1)]
# 남은 의문은 한 줄에 하나씩 저장한다. 공백을 합친 뒤에 비었는지 본다.
OneLine = Annotated[
    Text, BeforeValidator(lambda text: " ".join(text.split()) if isinstance(text, str) else text)
]

InvestigationKind = Literal["investigation", "chat_answer"]
HypothesisStatus = Literal["kept", "excluded", "unverified"]
UnverifiedReason = Literal[
    "query_failed", "missing", "low_count", "permission_denied", "query_limit", "stopped_early"
]
CounterResult = Literal["found", "not_found", "not_checked"]
IssueType = Literal["stockout", "price_error", "price_change", "other_promo"]
SentenceKind = Literal["observed", "inferred", "unverified", "suggested_action", "notice"]
StopReason = Literal["explained", "no_more_data", "query_limit", "failed"]
SuggestedAction = Literal["keep_watching", "request_check", "note_for_later", "external_change"]


class Ref(_Contract):
    """조회 결과의 한 줄. 결과가 0건이면 row_key는 None이다."""

    query_no: int = Field(ge=1)
    row_key: Text | None


class Evidence(_Contract):
    refs: list[Ref]
    note: str


class CounterEvidence(Evidence):
    result: CounterResult

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.result == "not_checked" and self.refs:
            raise ValueError("찾지 않았으면 refs를 비운다")
        return self


class ConfirmedIssue(_Contract):
    """실제로 있었지만 두 그룹이 똑같이 겪은 일."""

    issue_type: IssueType
    product_code: Text
    refs: list[Ref]


class Hypothesis(_Contract):
    hypothesis_code: Text
    label: Text
    expected: Text
    status: HypothesisStatus
    unverified_reason: UnverifiedReason | None
    evidence: Evidence
    counter_evidence: CounterEvidence
    confirmed_issues: list[ConfirmedIssue]

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.unverified_reason is not None and self.status != "unverified":
            raise ValueError("unverified_reason은 unverified일 때만 적는다")
        return self


class Sentence(_Contract):
    """계약 4의 문장. 답변 검사를 통과한 것만 저장한다(docs/tools/answer-check.md 1절)."""

    text: Text
    kind: SentenceKind
    refs: list[Ref]
    unverified_reason: UnverifiedReason | None

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.unverified_reason is not None and self.kind != "unverified":
            raise ValueError("unverified_reason은 unverified일 때만 적는다")
        return self


class InvestigationResult(_Contract):
    """끝난 조사의 결론. 실패했으면 stop_reason만 있고 나머지는 비어 있다.

    실패가 아닌데 sentences가 None이면 답변 검사에서 문장이 모두 빠져 정해진 안내문을 보여 준다.
    confidential_docs는 인용한 대외비 문서의 이름이다. 비었으면 contains_confidential이 false다.
    """

    stop_reason: StopReason
    hypotheses: list[Hypothesis]
    sentences: list[Sentence] | None
    suggested_action: SuggestedAction | None
    open_questions: list[OneLine]
    confidential_docs: list[Text]

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.stop_reason == "failed":
            lists = (self.hypotheses, self.open_questions, self.confidential_docs)
            if any(lists) or self.sentences is not None or self.suggested_action is not None:
                raise ValueError("failed면 결론을 비운다")
        elif not self.hypotheses or self.suggested_action is None:
            raise ValueError("끝난 조사에는 원인 후보와 대응 방향이 있다")
        if self.sentences == []:
            raise ValueError("문장이 없으면 sentences를 None으로 둔다")
        if len({each.hypothesis_code for each in self.hypotheses}) != len(self.hypotheses):
            raise ValueError("hypothesis_code가 겹친다")
        return self


FAILED = InvestigationResult(
    stop_reason="failed",
    hypotheses=[],
    sentences=None,
    suggested_action=None,
    open_questions=[],
    confidential_docs=[],
)


class InvestigationQuery(_Contract):
    """조회 한 번. period_to는 끝일 다음 날 0시다. 끝 시각은 기간에 들어가지 않는다."""

    seq_no: int = Field(ge=1)
    source: Text
    params: dict[str, JsonValue]
    period_from: KstDatetime | None
    period_to: KstDatetime | None
    selection_reason: Text
    result: ToolResult
    queried_at: KstDatetime

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.seq_no != self.result.query_no:
            raise ValueError("seq_no와 result의 query_no는 같다")
        return self


class Investigation(_Contract):
    """저장된 조사 하나(kind가 investigation). 진행 중이면 finished_at과 result가 None이다."""

    investigation_id: int
    experiment_id: int
    check_id: int
    job_id: int | None
    conversation_id: int | None
    question_text: Text | None
    asked_by: Text | None
    prev_investigation_id: int | None
    started_at: KstDatetime
    finished_at: KstDatetime | None
    queries: list[InvestigationQuery]
    result: InvestigationResult | None

    @model_validator(mode="after")
    def _check(self) -> Self:
        if (self.finished_at is None) != (self.result is None):
            raise ValueError("finished_at과 result는 함께 비운다")
        return self
