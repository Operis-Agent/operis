"""시험할 때 AI 대신 돌려주는 답. 설계는 docs/investigation/ai-client.md 5절."""

from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from operis.contracts.llm_call import CallStatus, LlmRequest, LlmResponse, LlmTask, Text


class _Setting(BaseModel):
    # 잘못 적은 칸을 무시하면 끊기지 않은 채 시험이 통과한다.
    model_config = ConfigDict(frozen=True, extra="forbid")


class FakeAnswer(_Setting):
    task: LlmTask
    step: Text
    response: LlmResponse


class FakeAnswers:
    """task와 step이 같은 답을 적은 순서대로 한 번씩 준다."""

    def __init__(self, answers: list[FakeAnswer]) -> None:
        self._left = list(answers)

    @classmethod
    def read(cls, path: Path) -> "FakeAnswers":
        return cls(TypeAdapter(list[FakeAnswer]).validate_json(path.read_bytes()))

    def next(self, request: LlmRequest) -> LlmResponse:
        for index, answer in enumerate(self._left):
            if (answer.task, answer.step) == (request.task, request.step):
                del self._left[index]
                return answer.response.model_copy(update={"prompt_version": request.prompt_version})
        raise LookupError(f"{request.task}의 {request.step} 단계에 남은 가짜 답이 없다")


class Cut(_Setting):
    """AI가 답하지 않은 것처럼 끊을 곳. step이 None이면 그 task의 모든 단계다."""

    task: LlmTask
    step: Text | None = None
    from_call: int = Field(default=1, ge=1)
    status: CallStatus = "unavailable"


class Cutter:
    def __init__(self, cut: Cut) -> None:
        if cut.status == "ok":
            raise ValueError("끊을 때 돌려줄 status는 ok일 수 없다")
        self._cut = cut
        self._calls = 0

    def status_for(self, request: LlmRequest) -> CallStatus | None:
        """끊을 호출이면 돌려줄 상태를 준다. 호출마다 한 번만 부른다."""
        cut = self._cut
        if request.task != cut.task or cut.step not in (None, request.step):
            return None
        self._calls += 1
        return cut.status if self._calls >= cut.from_call else None
