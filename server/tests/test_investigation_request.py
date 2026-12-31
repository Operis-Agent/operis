import json
from typing import Any

import pytest
from pydantic import BaseModel, ValidationError

from operis.contracts.investigation_request import (
    InvestigationReceipt,
    InvestigationRequest,
    InvestigationTarget,
)
from operis.contracts.investigation_request_fakes import (
    RECEIPT_ACCEPTED,
    REQUEST_BY_CHECK,
    REQUEST_BY_MARKETER,
)

# chat-agent.md 7절의 예시
REQUEST: dict[str, Any] = {
    "experiment_id": 1,
    "target_date": "2027-01-27",
    "request_text": "검색 쪽을 더 봐 줘",
    "requested_by": "marketer.kim",
    "conversation_id": 1,
}
TARGET: dict[str, Any] = {"experiment_id": 1, "target_date": "2027-01-27"}
RECEIPT: dict[str, Any] = {
    "query_no": 5,
    "receipt_status": "accepted",
    "job_id": 31,
    "target": TARGET,
    "reason": None,
}
NO_CHECK: dict[str, Any] = {
    "receipt_status": "declined",
    "job_id": None,
    "target": TARGET | {"target_date": None},
    "reason": "no_check",
}


@pytest.mark.parametrize(
    ("fake", "example"),
    [
        (REQUEST_BY_MARKETER, REQUEST),
        (
            REQUEST_BY_CHECK,
            REQUEST | {"request_text": None, "requested_by": None, "conversation_id": None},
        ),
        (RECEIPT_ACCEPTED, RECEIPT),
    ],
    ids=["마케터가 부탁함", "점검 worker가 넣음", "접수됨"],
)
def test_json_is_the_documented_shape(fake: BaseModel, example: dict[str, Any]) -> None:
    text = fake.model_dump_json()

    assert json.loads(text) == example
    assert type(fake).model_validate_json(text) == fake


@pytest.mark.parametrize("model", [InvestigationRequest, InvestigationTarget, InvestigationReceipt])
def test_no_key_can_be_left_out(model: type[BaseModel]) -> None:
    assert all(field.is_required() for field in model.model_fields.values())


@pytest.mark.parametrize(
    "change",
    [
        {"receipt_status": "already_running", "job_id": None},
        NO_CHECK,
        {"receipt_status": "declined", "job_id": None, "reason": "data_issue"},
        {"receipt_status": "enqueue_failed", "job_id": None, "reason": "queue_error"},
    ],
    ids=["이미 조사 중", "점검한 날이 없음", "집계 문제", "넣지 못함"],
)
def test_allowed_receipts(change: dict[str, Any]) -> None:
    InvestigationReceipt.model_validate(RECEIPT | change)


@pytest.mark.parametrize(
    ("model", "values", "message"),
    [
        (InvestigationRequest, REQUEST | {"requested_by": None}, "함께 비운다"),
        (InvestigationRequest, REQUEST | {"conversation_id": None}, "함께 비운다"),
        (InvestigationRequest, REQUEST | {"target_date": None}, "valid date"),
        (InvestigationReceipt, RECEIPT | {"reason": "no_check"}, "맞지 않는 reason"),
        (InvestigationReceipt, RECEIPT | NO_CHECK | {"reason": None}, "맞지 않는 reason"),
        (InvestigationReceipt, RECEIPT | {"job_id": None}, "job_id는"),
        (InvestigationReceipt, RECEIPT | {"receipt_status": "already_running"}, "job_id는"),
        (InvestigationReceipt, RECEIPT | NO_CHECK | {"target": TARGET}, "target_date는"),
        (
            InvestigationReceipt,
            RECEIPT | {"target": TARGET | {"target_date": None}},
            "target_date는",
        ),
    ],
)
def test_broken_values_are_refused(
    model: type[BaseModel], values: dict[str, Any], message: str
) -> None:
    with pytest.raises(ValidationError, match=message):
        model.model_validate(values)
