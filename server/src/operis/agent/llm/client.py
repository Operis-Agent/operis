"""AI를 부르는 공통 코드. 설계는 docs/investigation/ai-client.md.

실행 하나(run_id)에 LlmClient 하나를 만들고, 그 실행의 모든 호출을 여기로 한다.
"""

import logging
import os
import time
from collections.abc import Callable
from pathlib import Path

from pydantic import JsonValue

from operis.agent.llm.customer import has_customer_data
from operis.agent.llm.gemini import Attempt, Gemini
from operis.agent.llm.prompts import read_prompt
from operis.agent.llm.rehearsal import Cut, Cutter, FakeAnswers
from operis.agent.llm.schema import check, schema_to_send
from operis.contracts.llm_call import LlmRequest, LlmResponse
from operis.contracts.run_log import CallRecord

logger = logging.getLogger(__name__)


class CustomerDataError(Exception):
    """보낼 글에 고객별 기록이 있어 AI를 부르지 않았다. 부른 쪽은 실행을 failed로 끝낸다."""


class LlmClient:
    """save_call은 기록 한 줄을 저장한다. agent는 DB에 연결하지 않으므로 worker가 넘긴다.

    max_wait_s는 한도를 넘었을 때 기다릴 수 있는 시간이다. 대화는 10초를 넣는다.
    """

    def __init__(
        self,
        run_id: int,
        save_call: Callable[[CallRecord], None],
        *,
        max_wait_s: float = 60,
        fakes: FakeAnswers | None = None,
        cut: Cut | None = None,
    ) -> None:
        self._run_id = run_id
        self._save_call = save_call
        self._max_wait_s = max_wait_s
        self._fakes = fakes
        self._cutter = None if cut is None else Cutter(cut)
        self._model = os.environ.get("LLM_MODEL", "gemini-3.6-flash")
        self._gemini: Gemini | None = None
        self._seq_no = 0

    @classmethod
    def from_settings(
        cls, run_id: int, save_call: Callable[[CallRecord], None], *, max_wait_s: float = 60
    ) -> "LlmClient":
        """환경 변수 LLM_FAKE_ANSWERS(파일)와 LLM_CUT(JSON)을 읽는다."""
        fake_path, cut = os.environ.get("LLM_FAKE_ANSWERS"), os.environ.get("LLM_CUT")
        if cut and os.environ.get("TEST_MODE") != "1":
            raise RuntimeError("LLM_CUT은 TEST_MODE=1인 시험 환경에서만 쓴다")
        return cls(
            run_id,
            save_call,
            max_wait_s=max_wait_s,
            fakes=FakeAnswers.read(Path(fake_path)) if fake_path else None,
            cut=Cut.model_validate_json(cut) if cut else None,
        )

    def call(self, request: LlmRequest) -> LlmResponse:
        """AI의 실패는 status로 돌려준다. 예외는 코드나 설정의 잘못이다."""
        if request.run_id != self._run_id:
            raise ValueError("다른 실행의 run_id다")
        body = _request_body(request)
        _refuse_customer_data(request, body)

        if self._cutter and (status := self._cutter.status_for(request)):
            attempts = [Attempt(status, latency_ms=0)]
            self._record(request, body, attempts[0], self._model)
        elif self._fakes:
            return self._fake(request, body, self._fakes)
        else:
            attempts = self._ask(request, body)
        return self._response(request, attempts)

    def _fake(
        self, request: LlmRequest, body: dict[str, JsonValue], fakes: FakeAnswers
    ) -> LlmResponse:
        response = fakes.next(request)
        if response.answer is not None:
            check(response.answer, request.output_schema)
        received = response.model_dump(mode="json", include={"answer", "tool_call"})
        attempt = Attempt(
            response.status,
            response.latency_ms,
            tokens_in=response.tokens_in,
            tokens_out=response.tokens_out,
            response_body=received if response.status == "ok" else None,
        )
        self._record(request, body, attempt, response.model)
        return response

    def _ask(self, request: LlmRequest, body: dict[str, JsonValue]) -> list[Attempt]:
        """까닭이 달라도 다시 부르는 것은 한 번뿐이다."""
        if self._gemini is None:
            self._gemini = Gemini(self._model)
        has_tools = request.tools is not None
        first = self._gemini.ask(body, has_tools)
        self._record(request, body, first, self._model)
        if not first.retry or first.wait_s > self._max_wait_s:
            return [first]

        time.sleep(first.wait_s)
        if first.advice:
            body = body | {"prompt": f"{body['prompt']}\n\n{first.advice}"}
        second = self._gemini.ask(body, has_tools)
        self._record(request, body, second, self._model)
        return [first, second]

    def _response(self, request: LlmRequest, attempts: list[Attempt]) -> LlmResponse:
        last = attempts[-1]
        return LlmResponse(
            status=last.status,
            answer=last.answer,
            tool_call=last.tool_call,
            tokens_in=_total([each.tokens_in for each in attempts]),
            tokens_out=_total([each.tokens_out for each in attempts]),
            latency_ms=sum(each.latency_ms for each in attempts),
            model=self._model,
            prompt_version=request.prompt_version,
        )

    def _record(
        self, request: LlmRequest, body: dict[str, JsonValue], attempt: Attempt, model: str
    ) -> None:
        self._seq_no += 1
        self._save_call(
            CallRecord(
                run_id=request.run_id,
                seq_no=self._seq_no,
                step=request.step,
                task=request.task,
                model=model,
                prompt_name=request.prompt_name,
                prompt_version=request.prompt_version,
                tokens_in=attempt.tokens_in,
                tokens_out=attempt.tokens_out,
                latency_ms=attempt.latency_ms,
                status=attempt.status,
                request_body=body,
                response_body=attempt.response_body,
            )
        )


def _total(counts: list[int | None]) -> int | None:
    """아는 것만 더한다. 하나도 모르면 None이다."""
    known = [count for count in counts if count is not None]
    return sum(known) if known else None


def _refuse_customer_data(request: LlmRequest, body: dict[str, JsonValue]) -> None:
    if has_customer_data(body):
        # 찾은 글은 남기지 않는다(ai-client.md 3절).
        logger.error(
            "보낼 글에 고객별 기록이 있어 AI를 부르지 않음: run_id=%s task=%s step=%s",
            request.run_id,
            request.task,
            request.step,
        )
        raise CustomerDataError(f"{request.task}의 {request.step} 단계에서 막음")


def _request_body(request: LlmRequest) -> dict[str, JsonValue]:
    """AI에게 보낼 글. 지시와 자료를 나눠 담는다(docs/common/security.md 5절)."""
    prompt = read_prompt(request.prompt_name)
    if prompt.version != request.prompt_version:
        raise ValueError(
            f"지시문 {prompt.name}의 파일은 {prompt.version}인데 {request.prompt_version}을 넣었다"
        )
    return {
        "prompt": prompt.text,
        "context": request.context,
        "output_schema": schema_to_send(request),
    }
