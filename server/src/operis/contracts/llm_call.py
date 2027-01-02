"""계약 2. AI를 부를 때 넣는 값과 돌려받는 값. 칸의 뜻은 docs/investigation/ai-client.md 1절."""

from typing import Annotated, Literal, Self

from pydantic import ConfigDict, Field, JsonValue, model_validator

from operis.contracts.tool_result import _Contract

Text = Annotated[str, Field(min_length=1)]
Count = Annotated[int, Field(ge=0)]
LlmTask = Literal[
    "investigation", "chat", "experiment_plan", "record_draft", "answer_check", "auto_scoring"
]
CallStatus = Literal["ok", "invalid_format", "timeout", "rate_limited", "refused", "unavailable"]


class _NoInputInErrors(_Contract):
    # 틀린 값을 알리는 오류에 보낸 글이나 받은 글이 섞여 로그에 남지 않게 한다.
    model_config = ConfigDict(hide_input_in_errors=True)


class LlmRequest(_NoInputInErrors):
    """context에는 자료만 넣는다. 지시는 prompt_name의 파일에 있다."""

    task: LlmTask
    prompt_name: Text
    prompt_version: Text
    context: list[JsonValue]
    output_schema: dict[str, JsonValue]
    tools: Annotated[list[Text], Field(min_length=1)] | None = None
    run_id: int
    step: Text


class ToolCall(_NoInputInErrors):
    """AI가 고른 도구. params가 맞는지는 도구가 본다."""

    name: Text
    params: dict[str, JsonValue]
    reason: Text


class LlmResponse(_NoInputInErrors):
    """다시 불렀으면 토큰과 시간은 합계다."""

    status: CallStatus
    answer: dict[str, JsonValue] | None
    tool_call: ToolCall | None
    tokens_in: Count | None
    tokens_out: Count | None
    latency_ms: Count
    model: Text
    prompt_version: Text

    @model_validator(mode="after")
    def _check(self) -> Self:
        given = (self.answer is not None) + (self.tool_call is not None)
        if given != (self.status == "ok"):
            raise ValueError("ok면 answer와 tool_call 가운데 하나만 적고, 아니면 둘 다 비운다")
        return self
