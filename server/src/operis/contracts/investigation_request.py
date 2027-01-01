"""계약 6. 조사 맡기기. 칸의 뜻은 docs/chat/chat-agent.md 7절.

queue에는 InvestigationRequest를 넣고, '조사 부탁하기' 도구는 InvestigationReceipt를 돌려준다.
도구지만 자료를 읽지 않아 계약 1의 ToolResult를 쓰지 않는다.
"""

from datetime import date
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from operis.contracts.tool_result import _Contract

ReceiptStatus = Literal["accepted", "already_running", "declined", "enqueue_failed"]
ReceiptReason = Literal["no_check", "data_issue", "queue_error"]

_REASONS: dict[ReceiptStatus, set[ReceiptReason | None]] = {
    "accepted": {None},
    "already_running": {None},
    "declined": {"no_check", "data_issue"},
    "enqueue_failed": {"queue_error"},
}


class InvestigationRequest(_Contract):
    """queue에 넣는 값. 점검 worker가 넣은 작업은 뒤의 세 칸이 None이다."""

    experiment_id: int
    target_date: date
    request_text: Annotated[str, Field(min_length=1)] | None
    requested_by: Annotated[str, Field(min_length=1)] | None
    conversation_id: int | None

    @model_validator(mode="after")
    def _check(self) -> Self:
        asked = (self.request_text, self.requested_by, self.conversation_id)
        if len({value is None for value in asked}) != 1:
            raise ValueError("부탁한 말, 사람, 대화는 함께 적거나 함께 비운다")
        return self


class InvestigationTarget(_Contract):
    experiment_id: int
    target_date: date | None


class InvestigationReceipt(_Contract):
    """'조사 부탁하기' 도구가 돌려주는 값."""

    query_no: int = Field(ge=1)
    receipt_status: ReceiptStatus
    job_id: int | None
    target: InvestigationTarget
    reason: ReceiptReason | None

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.reason not in _REASONS[self.receipt_status]:
            raise ValueError(f"{self.receipt_status}에 맞지 않는 reason이다")
        if (self.receipt_status == "accepted") != (self.job_id is not None):
            raise ValueError("job_id는 queue에 넣었을 때만, 넣었으면 반드시 적는다")
        if (self.reason == "no_check") != (self.target.target_date is None):
            raise ValueError("target_date는 점검한 날이 없을 때만 비운다")
        return self
