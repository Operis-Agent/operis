"""계약 8. AI를 부를 때마다 남기는 한 줄(calls). 칸의 뜻은 docs/evaluation/run-log.md 1절."""

from pydantic import ConfigDict, Field, JsonValue

from operis.contracts.llm_call import CallStatus, Count, LlmTask, Text
from operis.contracts.tool_result import _Contract


class CallRecord(_Contract):
    model_config = ConfigDict(hide_input_in_errors=True)

    run_id: int
    seq_no: int = Field(ge=1)
    step: Text
    task: LlmTask
    model: Text
    prompt_name: Text
    prompt_version: Text
    tokens_in: Count | None
    tokens_out: Count | None
    latency_ms: Count
    status: CallStatus
    request_body: dict[str, JsonValue]
    response_body: dict[str, JsonValue] | None
