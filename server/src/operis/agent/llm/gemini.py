"""Gemini를 한 번 부르고 결과를 계약 2의 상태로 나눈다. 다시 부르는 것은 client.py가 한다."""

import json
import logging
import os
import time
from dataclasses import dataclass
from typing import Any

import httpx2
from google.genai.errors import APIError
from langchain_core.messages import AIMessage
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_google_genai.chat_models import ChatGoogleGenerativeAIError
from pydantic import JsonValue, SecretStr

from operis.agent.llm.customer import has_customer_data
from operis.agent.llm.schema import WrongFormat, read_answer
from operis.contracts.llm_call import CallStatus, ToolCall

logger = logging.getLogger(__name__)

TIMEOUT_S = 120.0
_MAX_OUTPUT_TOKENS = 8192
_GATEWAY = "https://ucanai.kr"  # docs/investigation/model-comparison.md 2절


@dataclass(frozen=True)
class Attempt:
    """한 번 부른 결과. 도구를 골랐으면 tool_call, 답을 썼으면 answer가 있다."""

    status: CallStatus
    latency_ms: int
    answer: dict[str, JsonValue] | None = None
    tool_call: ToolCall | None = None
    tokens_in: int | None = None
    tokens_out: int | None = None
    response_body: dict[str, JsonValue] | None = None
    # 다시 부를 수 있는지. 한도 초과면 wait_s만큼 기다린 뒤다.
    retry: bool = False
    wait_s: float = 0
    advice: str | None = None  # 다시 부를 때 지시문 뒤에 붙일 말


class Gemini:
    def __init__(self, model: str, timeout_s: float = TIMEOUT_S) -> None:
        self._chat = ChatGoogleGenerativeAI(
            model=model,
            google_api_key=SecretStr(os.environ["GEMINI_API_KEY"]),
            base_url=os.environ.get("GEMINI_BASE_URL", _GATEWAY),
            thinking_level="low",
            max_output_tokens=_MAX_OUTPUT_TOKENS,
            timeout=timeout_s,
            # 라이브러리가 몰래 다시 부르면 기록에 남지 않는다. 1이 '다시 부르지 않음'이다.
            max_retries=1,
            response_mime_type="application/json",
            use_interactions_api=False,
        )

    def ask(self, body: dict[str, Any], has_tools: bool) -> Attempt:
        started = time.monotonic()
        try:
            message = self._chat.invoke(
                [("system", body["prompt"]), ("human", _context_text(body["context"]))],
                response_json_schema=body["output_schema"],
            )
        except (ChatGoogleGenerativeAIError, APIError, httpx2.TransportError) as error:
            return _failed(error, _since(started))
        except ValueError as error:
            # 200인데 읽을 수 없는 응답이다. 게이트웨이의 안내 화면이나 끊긴 본문이 그렇다.
            logger.error("Gemini의 응답을 읽지 못함: %s", type(error).__name__)
            return Attempt("unavailable", _since(started), retry=True)
        return _read(message, body["output_schema"], has_tools, _since(started))


def _context_text(context: list[JsonValue]) -> str:
    """글은 그대로, 나머지는 JSON으로 적는다. 빈 글은 보낼 수 없다."""
    parts = [
        each if isinstance(each, str) else json.dumps(each, ensure_ascii=False) for each in context
    ]
    return "\n\n".join(part for part in parts if part.strip()) or "(자료 없음)"


def _since(started: float) -> int:
    return round((time.monotonic() - started) * 1000)


def _failed(error: Exception, latency_ms: int) -> Attempt:
    if isinstance(error, httpx2.TimeoutException):
        return Attempt("timeout", latency_ms, retry=True)
    if isinstance(error, httpx2.TransportError):
        return Attempt("unavailable", latency_ms, retry=True)

    api_error = error if isinstance(error, APIError) else error.__cause__
    code = api_error.code if isinstance(api_error, APIError) else None
    # 오류의 글에는 보낸 내용이 섞일 수 있어 번호만 남긴다.
    logger.error("Gemini가 오류를 돌려줌: %s", code)
    if code in (408, 504):
        return Attempt("timeout", latency_ms, retry=True)
    if code == 429:
        wait_s = _retry_delay(api_error)
        return Attempt("rate_limited", latency_ms, retry=wait_s is not None, wait_s=wait_s or 0)
    # 키나 요청이 틀렸으면(4xx) 다시 불러도 같다.
    return Attempt("unavailable", latency_ms, retry=code is None or code >= 500)


def _retry_delay(error: object) -> float | None:
    """AI 서비스가 알려준 기다릴 시간(초). 없으면 None이다."""
    details = getattr(error, "details", None)
    inner = details.get("error") if isinstance(details, dict) else None
    listed = inner.get("details") if isinstance(inner, dict) else None
    found = [each.get("retryDelay") for each in listed or [] if isinstance(each, dict)]
    headers = getattr(getattr(error, "response", None), "headers", None) or {}
    for value in (*found, headers.get("retry-after")):
        try:
            seconds = float(str(value).removesuffix("s"))
        except ValueError:
            continue
        if 0 <= seconds < float("inf"):
            return seconds
    return None


def _read(
    message: AIMessage, schema: dict[str, JsonValue], has_tools: bool, latency_ms: int
) -> Attempt:
    metadata = message.response_metadata
    usage = message.usage_metadata
    text = str(message.text)
    finish = metadata.get("finish_reason")
    received: dict[str, Any] = {
        "latency_ms": latency_ms,
        "tokens_in": usage["input_tokens"] if usage else None,
        "tokens_out": usage["output_tokens"] if usage else None,
        "response_body": {"text": text, "finish_reason": finish},
    }
    if has_customer_data(text):
        return _with_customer_data(received)
    match metadata.get("normalized_finish_reason"):
        case "stop":
            try:
                answer, tool_call = read_answer(text, schema, has_tools)
            except WrongFormat as error:
                advice = f"앞의 답은 받을 형식과 달랐다. 아래를 고쳐 처음부터 다시 쓴다.\n{error}"
                return Attempt("invalid_format", **received, retry=True, advice=advice)
            # 글에서는 \\u0043US-처럼 적혀 안 보일 수 있어 읽은 값도 본다.
            if has_customer_data(answer if tool_call is None else tool_call.model_dump()):
                return _with_customer_data(received)
            return Attempt("ok", **received, answer=answer, tool_call=tool_call)
        case "length":
            advice = "앞의 답은 너무 길어 잘렸다. 처음부터 더 짧게 쓴다."
            return Attempt("invalid_format", **received, retry=True, advice=advice)
        case "refusal" | "content_filter":
            return Attempt("refused", **received)
        case "error":
            advice = "앞의 답은 받을 형식과 달랐다. 형식에 맞춰 처음부터 다시 쓴다."
            return Attempt("invalid_format", **received, retry=True, advice=advice)
        case _:
            # 끝까지 썼다는 표시가 없다.
            return Attempt("unavailable", **received, retry=True)


def _with_customer_data(received: dict[str, Any]) -> Attempt:
    """보낸 글에 없었으므로 지어낸 번호다. 기록에 남기지 않고 다시 쓰게 한다."""
    body = received["response_body"] | {"text": "(고객 번호가 있어 남기지 않음)"}
    advice = "앞의 답에는 고객 번호가 있었다. 고객 번호나 고객별 기록 없이 처음부터 다시 쓴다."
    return Attempt(
        "invalid_format", **received | {"response_body": body}, retry=True, advice=advice
    )
