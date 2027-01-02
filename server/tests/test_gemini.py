"""진짜 라이브러리로 이 컴퓨터의 가짜 Gemini 서버를 부른다."""

import json
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from operis.agent.llm import client as client_module
from operis.agent.llm import gemini, prompts
from operis.agent.llm.client import LlmClient
from operis.agent.llm.schema import TOOL_PARAMS, WrongFormat, read_answer, schema_to_send
from operis.contracts.llm_call import LlmRequest, LlmResponse
from operis.contracts.run_log import CallRecord
from operis.data_access.tools import (
    documents,
    other_promotions,
    price_changes,
    product_sales,
    product_views,
    stock,
)

ANSWER_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"kind": {"$ref": "#/$defs/Kind"}},
    "required": ["kind"],
    "$defs": {"Kind": {"enum": ["kept", "excluded"]}},
}
TOOL_CALL: dict[str, Any] = {
    "name": "stock",
    "params": {
        "product_group": "non_promo",
        "product_codes": None,
        "period_from": "2027-02-01",
        "period_to": "2027-02-03",
        "size_code": None,
    },
    "reason": "품절을 본다.",
}
SLOW = "slow"
CLOSED = "closed"
HTML = "html"
BROKEN_GZIP = "broken gzip"
type Reply = tuple[int, dict[str, Any]] | str


class FakeGemini:
    def __init__(self) -> None:
        self.replies: list[Reply] = []
        self.received: list[dict[str, Any]] = []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                pass

            def do_POST(self) -> None:
                length = int(self.headers["content-length"])
                fake.received.append(json.loads(self.rfile.read(length)))
                reply = fake.replies.pop(0)
                if reply == SLOW:
                    time.sleep(0.5)
                if reply in (HTML, BROKEN_GZIP):
                    self.send_response(200)
                    if reply == BROKEN_GZIP:
                        self.send_header("content-encoding", "gzip")
                    self.send_header("content-length", "4")
                    self.end_headers()
                    self.wfile.write(b"<p/>")
                    return
                if isinstance(reply, str):
                    self.close_connection = True
                    return
                code, body = reply
                data = json.dumps(body).encode()
                self.send_response(code)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        # 기본 간격(0.5초)이면 테스트마다 서버를 닫을 때 그만큼 기다린다.
        threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True).start()


def says(value: Any, finish: str = "STOP") -> Reply:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return 200, {
        "candidates": [
            {"content": {"role": "model", "parts": [{"text": text}]}, "finishReason": finish}
        ],
        "usageMetadata": {
            "promptTokenCount": 100,
            "candidatesTokenCount": 7,
            "thoughtsTokenCount": 3,
            "totalTokenCount": 110,
        },
    }


def fails(code: int, *details: dict[str, str]) -> Reply:
    return code, {"error": {"code": code, "status": "X", "message": "X", "details": [*details]}}


@pytest.fixture
def server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeGemini]:
    folder = tmp_path / "investigation" / "prompts"
    folder.mkdir(parents=True)
    (folder / "investigation.judge.md").write_text("v2\n판정한다.\n", encoding="utf-8")
    monkeypatch.setattr(prompts, "PROMPT_ROOT", tmp_path)
    fake = FakeGemini()
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    monkeypatch.setenv("GEMINI_BASE_URL", f"http://127.0.0.1:{fake.server.server_port}")
    monkeypatch.delenv("LLM_MODEL", raising=False)
    yield fake
    fake.server.shutdown()
    fake.server.server_close()


@pytest.fixture
def waits(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    slept: list[float] = []

    class Clock:
        sleep = staticmethod(slept.append)

    monkeypatch.setattr(client_module, "time", Clock)
    return slept


def ask(
    saved: list[CallRecord] | None = None,
    *,
    tools: list[str] | None = None,
    context: list[Any] | None = None,
    max_wait_s: float = 60,
) -> LlmResponse:
    request = LlmRequest(
        task="investigation",
        prompt_name="investigation.judge",
        prompt_version="v2",
        context=context or [],
        output_schema=ANSWER_SCHEMA,
        tools=tools,
        run_id=1,
        step="judge",
    )
    save = (lambda _: None) if saved is None else saved.append
    return LlmClient(1, save, max_wait_s=max_wait_s).call(request)


def test_answer_comes_back_with_tokens(server: FakeGemini) -> None:
    server.replies = [says({"kind": "kept"})]
    saved: list[CallRecord] = []

    response = ask(saved, context=["<자료>\n조항\n</자료>", {"rows": [1]}])

    assert (response.status, response.answer, response.tool_call) == ("ok", {"kind": "kept"}, None)
    assert (response.tokens_in, response.tokens_out) == (100, 10)
    assert [each.response_body for each in saved] == [
        {"text": '{"kind": "kept"}', "finish_reason": "STOP"}
    ]
    sent = server.received[0]
    assert sent["systemInstruction"]["parts"] == [{"text": "판정한다."}]
    assert sent["contents"][0]["parts"] == [{"text": '<자료>\n조항\n</자료>\n\n{"rows": [1]}'}]
    config = sent["generationConfig"]
    assert config["responseJsonSchema"] == ANSWER_SCHEMA
    assert config["maxOutputTokens"] == 8192
    assert config["thinkingConfig"] == {"thinking_level": "LOW"}
    assert "temperature" not in config


def test_ai_can_choose_a_tool_or_answer(server: FakeGemini) -> None:
    server.replies = [says({"tool_call": TOOL_CALL}), says({"answer": {"kind": "excluded"}})]

    chosen = ask(tools=["stock", "past_cases"])
    answered = ask(tools=["stock", "past_cases"])

    assert chosen.answer is None and chosen.tool_call is not None
    assert chosen.tool_call.model_dump() == TOOL_CALL
    assert answered.answer == {"kind": "excluded"} and answered.tool_call is None


@pytest.mark.parametrize(
    ("wrong", "advice"),
    [
        ({"tool_call": TOOL_CALL | {"name": "product_views"}}, "name은 stock"),
        (
            {"tool_call": TOOL_CALL | {"params": TOOL_CALL["params"] | {"entry_path": "search"}}},
            "size_code",
        ),
        (
            {"tool_call": TOOL_CALL | {"params": {"period_from": "2027-02-01"}}},
            '$.tool_call.params: required ["product_group", "product_codes", "period_from"',
        ),
        ({"tool_call": TOOL_CALL, "answer": {"kind": "kept"}}, "하나만"),
        ({"kind": "kept"}, "하나만"),
    ],
    ids=[
        "주지 않은 도구",
        "그 도구에 없는 조건",
        "빠진 조건",
        "답과 도구를 함께",
        "감싸지 않음",
    ],
)
def test_wrong_choice_is_asked_again(server: FakeGemini, wrong: Any, advice: str) -> None:
    server.replies = [says(wrong), says({"tool_call": TOOL_CALL})]
    assert ask(tools=["stock"]).status == "ok"
    again = server.received[1]["systemInstruction"]["parts"][0]["text"]
    assert advice in again
    # AI가 쓴 말은 지시문에 넣지 않는다.
    assert "품절을 본다" not in again


@pytest.mark.parametrize(
    ("bad", "status", "advice"),
    [
        (says({"kind": "other"}), "invalid_format", "$.kind"),
        (says("글만 씀"), "invalid_format", "JSON이 아니다"),
        (says('{"kind": NaN}'), "invalid_format", "숫자"),
        (says('{"kind": 1e999}'), "invalid_format", "숫자"),
        # 모양이 맞아 보여도 잘린 답은 쓰지 않는다.
        (says({"kind": "kept"}, "MAX_TOKENS"), "invalid_format", "더 짧게"),
        (says({"kind": "kept"}, "MALFORMED_RESPONSE"), "invalid_format", "형식"),
        (says({"kind": "kept"}, "OTHER"), "unavailable", None),
        ((200, {}), "unavailable", None),
        (HTML, "unavailable", None),
        (BROKEN_GZIP, "unavailable", None),
        (fails(503), "unavailable", None),
        (fails(504), "timeout", None),
        (SLOW, "timeout", None),
        (CLOSED, "unavailable", None),
    ],
)
def test_failures_are_asked_once_more(
    server: FakeGemini,
    monkeypatch: pytest.MonkeyPatch,
    bad: Reply,
    status: str,
    advice: str | None,
) -> None:
    if bad == SLOW:
        monkeypatch.setattr(
            client_module, "Gemini", lambda model: gemini.Gemini(model, timeout_s=0.1)
        )
    server.replies = [bad, bad, says({"kind": "kept"})]
    saved: list[CallRecord] = []

    response = ask(saved)

    assert (response.status, response.answer) == (status, None)
    assert [(each.seq_no, each.status) for each in saved] == [(1, status), (2, status)]
    assert response.latency_ms == sum(each.latency_ms for each in saved)
    known = [each.tokens_in for each in saved if each.tokens_in is not None]
    assert response.tokens_in == (sum(known) if known else None)
    again = server.received[1]["systemInstruction"]["parts"][0]["text"]
    assert again == "판정한다." if advice is None else advice in again


def test_second_answer_is_used(server: FakeGemini) -> None:
    server.replies = [fails(503), says({"kind": "kept"})]
    saved: list[CallRecord] = []
    assert ask(saved).answer == {"kind": "kept"}
    assert [each.status for each in saved] == ["unavailable", "ok"]


def test_only_one_retry_even_for_different_reasons(server: FakeGemini) -> None:
    server.replies = [fails(504), says("글만 씀"), says({"kind": "kept"})]
    assert ask().status == "invalid_format"
    assert len(server.received) == 2


@pytest.mark.parametrize(
    ("reply", "status"),
    [
        (says("", "SAFETY"), "refused"),
        (says({"kind": "kept"}, "RECITATION"), "refused"),
        ((200, {"promptFeedback": {"blockReason": "SAFETY"}}), "refused"),
        (fails(403), "unavailable"),
        (fails(400), "unavailable"),
    ],
)
def test_same_result_is_not_asked_again(server: FakeGemini, reply: Reply, status: str) -> None:
    server.replies = [reply]
    assert ask().status == status
    assert len(server.received) == 1


def retry_after(delay: str) -> Reply:
    return fails(429, {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": delay})


def test_rate_limit_waits_as_told(server: FakeGemini, waits: list[float]) -> None:
    server.replies = [retry_after("20s"), says({"kind": "kept"})]
    assert ask().status == "ok"
    assert waits == [20.0]


@pytest.mark.parametrize(
    ("reply", "max_wait_s"), [(fails(429), 60), (retry_after("61s"), 60), (retry_after("20s"), 10)]
)
def test_rate_limit_without_a_short_wait_stops(
    server: FakeGemini, waits: list[float], reply: Reply, max_wait_s: float
) -> None:
    server.replies = [reply]
    assert ask(max_wait_s=max_wait_s).status == "rate_limited"
    assert waits == []


@pytest.mark.parametrize(
    "text",
    [
        '{"kind": "CUS-000001"}',
        '{"kind": "kept", "note": "CUS-LIVE-0001"}',
        '{"kind": "kept", "note": "\\u0043US-000001"}',
        # 형식까지 틀렸거나 JSON 안에 JSON을 넣은 글
        '{"kind": "\\u0043US-000001"}',
        '{"kind": "\\u0063ustomer\\u005fid"}',
        '{"kind": "kept", "note": "{\\\\\\"id\\\\\\": \\\\\\"\\\\u0043US-000001\\\\\\"}"}',
    ],
)
def test_customer_number_in_the_answer_is_not_kept(server: FakeGemini, text: str) -> None:
    server.replies = [says(text), says({"kind": "kept"})]
    saved: list[CallRecord] = []

    response = ask(saved)

    assert response.answer == {"kind": "kept"}
    assert [each.status for each in saved] == ["invalid_format", "ok"]
    for kept in (str(saved), str(server.received)):
        assert "US-" not in kept and "ustomer" not in kept


def test_cut_off_answer_with_an_escaped_customer_number_is_not_kept(server: FakeGemini) -> None:
    server.replies = [says('{"kind": "\\u0043US-000001', "MAX_TOKENS"), says({"kind": "kept"})]
    saved: list[CallRecord] = []
    assert ask(saved).status == "ok"
    assert "US-" not in str(saved)


def test_tool_params_match_the_tools() -> None:
    allowed = {
        "product_views": product_views._ALLOWED,
        "product_sales": product_sales._ALLOWED,
        "stock": stock._ALLOWED,
        "price_changes": price_changes._ALLOWED,
        "other_promotions": other_promotions._ALLOWED,
        "company_documents": documents._ALLOWED,
        "past_cases": (),
    }
    params: dict[str, Any] = TOOL_PARAMS
    assert allowed == {name: tuple(schema["properties"]) for name, schema in params.items()}


def test_unknown_tool_is_an_error() -> None:
    request = LlmRequest(
        task="chat",
        prompt_name="chat",
        prompt_version="v1",
        context=[],
        output_schema={},
        tools=["no_such"],
        run_id=1,
        step="x",
    )
    with pytest.raises(ValueError, match="no_such"):
        schema_to_send(request)


def test_names_the_ai_made_up_are_not_sent_back() -> None:
    schema: dict[str, Any] = {
        "type": "object",
        "properties": {"notes": {"type": "object", "additionalProperties": {"type": "string"}}},
    }
    with pytest.raises(WrongFormat) as caught:
        read_answer('{"notes": {"\\u0043US-000001": 1}}', schema, has_tools=False)
    assert str(caught.value) == '$.notes.<이름>: type "string"'
