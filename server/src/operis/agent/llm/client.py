"""AI를 부르는 공통 코드. 설계는 docs/investigation/ai-client.md.

실행 하나(run_id)에 LlmClient 하나를 만들고, 그 실행의 모든 호출을 여기로 한다.
"""

import json
import logging
import os
import re
from collections.abc import Callable
from pathlib import Path

from pydantic import JsonValue

from operis.agent.llm.prompts import read_prompt
from operis.agent.llm.rehearsal import Cut, Cutter, FakeAnswers
from operis.contracts.llm_call import CallStatus, LlmRequest, LlmResponse
from operis.contracts.run_log import CallRecord

logger = logging.getLogger(__name__)

# JSON으로 바꾼 글에서는 줄바꿈이 \n이라 번호 앞에 n이 붙는다. 그래서 앞 글자는 보지 않는다.
_CUSTOMER = re.compile(r"CUS-[A-Z0-9]|(?i:cus-(?:live-)?\d|customer_id)")


class CustomerDataError(Exception):
    """보낼 글에 고객별 기록이 있어 AI를 부르지 않았다. 부른 쪽은 실행을 failed로 끝낸다."""


class LlmClient:
    """save_call은 기록 한 줄을 저장한다. agent는 DB에 연결하지 않으므로 worker가 넘긴다."""

    def __init__(
        self,
        run_id: int,
        save_call: Callable[[CallRecord], None],
        *,
        fakes: FakeAnswers | None = None,
        cut: Cut | None = None,
    ) -> None:
        self._run_id = run_id
        self._save_call = save_call
        self._fakes = fakes
        self._cutter = None if cut is None else Cutter(cut)
        self._model = os.environ.get("LLM_MODEL", "gemini-3.6-flash")
        self._seq_no = 0

    @classmethod
    def from_settings(cls, run_id: int, save_call: Callable[[CallRecord], None]) -> "LlmClient":
        """환경 변수 LLM_FAKE_ANSWERS(파일)와 LLM_CUT(JSON)을 읽는다."""
        fake_path, cut = os.environ.get("LLM_FAKE_ANSWERS"), os.environ.get("LLM_CUT")
        if cut and os.environ.get("TEST_MODE") != "1":
            raise RuntimeError("LLM_CUT은 TEST_MODE=1인 시험 환경에서만 쓴다")
        return cls(
            run_id,
            save_call,
            fakes=FakeAnswers.read(Path(fake_path)) if fake_path else None,
            cut=Cut.model_validate_json(cut) if cut else None,
        )

    def call(self, request: LlmRequest) -> LlmResponse:
        """AI의 실패는 status로 돌려준다. 예외는 코드나 설정의 잘못이다."""
        if request.run_id != self._run_id:
            raise ValueError("다른 실행의 run_id다")
        body = _request_body(request)
        if _CUSTOMER.search(json.dumps(body, ensure_ascii=False)):
            # 찾은 글은 남기지 않는다(ai-client.md 3절).
            logger.error(
                "보낼 글에 고객별 기록이 있어 AI를 부르지 않음: run_id=%s task=%s step=%s",
                request.run_id,
                request.task,
                request.step,
            )
            raise CustomerDataError(f"{request.task}의 {request.step} 단계에서 막음")

        response = self._answer(request)
        self._record(request, body, response)
        return response

    def _answer(self, request: LlmRequest) -> LlmResponse:
        if self._cutter and (status := self._cutter.status_for(request)):
            return self._no_answer(request, status)
        if self._fakes:
            return self._fakes.next(request)
        raise RuntimeError("Gemini는 아직 연결하지 않았다. LLM_FAKE_ANSWERS를 넣어 쓴다")

    def _no_answer(self, request: LlmRequest, status: CallStatus) -> LlmResponse:
        return LlmResponse(
            status=status,
            answer=None,
            tool_call=None,
            tokens_in=None,
            tokens_out=None,
            latency_ms=0,
            model=self._model,
            prompt_version=request.prompt_version,
        )

    def _record(
        self, request: LlmRequest, body: dict[str, JsonValue], response: LlmResponse
    ) -> None:
        self._seq_no += 1
        received = response.model_dump(mode="json", include={"answer", "tool_call"})
        self._save_call(
            CallRecord(
                run_id=request.run_id,
                seq_no=self._seq_no,
                step=request.step,
                task=request.task,
                model=response.model,
                prompt_name=request.prompt_name,
                prompt_version=request.prompt_version,
                tokens_in=response.tokens_in,
                tokens_out=response.tokens_out,
                latency_ms=response.latency_ms,
                status=response.status,
                request_body=body,
                response_body=received if response.status == "ok" else None,
            )
        )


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
        "output_schema": request.output_schema,
        "tools": list(request.tools) if request.tools else None,
    }
