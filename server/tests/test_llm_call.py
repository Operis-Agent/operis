import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel, ValidationError

from operis.agent.llm import prompts
from operis.agent.llm.client import CustomerDataError, LlmClient
from operis.agent.llm.rehearsal import Cut, FakeAnswer, FakeAnswers
from operis.agent.llm.schema import WrongFormat, schema_to_send
from operis.contracts.llm_call import LlmRequest, LlmResponse, ToolCall
from operis.contracts.llm_call_fakes import (
    REQUEST_CHOOSE_SOURCE,
    RESPONSE_ANSWER,
    RESPONSE_TOOL_CALL,
    RESPONSE_UNAVAILABLE,
)
from operis.contracts.run_log import CallRecord

# ai-client.md 1절의 예시
REQUEST: dict[str, Any] = {
    "task": "investigation",
    "prompt_name": "investigation.plan",
    "prompt_version": "v3",
    "context": [],
    "output_schema": {"type": "object"},
    "tools": ["product_views", "stock"],
    "run_id": 12,
    "step": "choose_source",
}
RESPONSE: dict[str, Any] = {
    "status": "ok",
    "answer": None,
    "tool_call": {
        "name": "product_views",
        "params": {
            "product_group": "non_promo",
            "period_from": "2027-01-21",
            "period_to": "2027-01-27",
            "entry_path": "home_banner",
        },
        "reason": "볼 기회가 A에서만 줄었는지 가른다.",
    },
    "tokens_in": 1800,
    "tokens_out": 90,
    "latency_ms": 2100,
    "model": "gemini-3.6-flash",
    "prompt_version": "v3",
}


@pytest.fixture(autouse=True)
def prompt_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "investigation" / "prompts"
    folder.mkdir(parents=True)
    (folder / "investigation.plan.md").write_text("v3\n볼 자료를 고른다.\n", encoding="utf-8")
    monkeypatch.setattr(prompts, "PROMPT_ROOT", tmp_path)
    return folder


def fakes(*responses: LlmResponse, step: str = "choose_source") -> FakeAnswers:
    return FakeAnswers(
        [FakeAnswer(task="investigation", step=step, response=each) for each in responses]
    )


def test_json_is_the_documented_shape() -> None:
    assert json.loads(REQUEST_CHOOSE_SOURCE.model_dump_json()) == REQUEST
    assert json.loads(RESPONSE_TOOL_CALL.model_dump_json()) == RESPONSE


def test_only_tools_can_be_left_out() -> None:
    optional = {name for name, field in LlmRequest.model_fields.items() if not field.is_required()}
    assert optional == {"tools"}
    assert all(field.is_required() for field in LlmResponse.model_fields.values())


@pytest.mark.parametrize(
    "change",
    [
        {"status": "timeout"},
        {"tool_call": None},
        {"answer": {"answer_text": "둘 다 적음"}},
    ],
    ids=["실패인데 도구가 있음", "ok인데 둘 다 없음", "답과 도구가 함께 있음"],
)
def test_answer_and_status_must_agree(change: dict[str, Any]) -> None:
    with pytest.raises(ValidationError, match="가운데 하나만"):
        LlmResponse.model_validate(RESPONSE | change)


@pytest.mark.parametrize(
    ("model", "values"),
    [
        (LlmRequest, REQUEST | {"context": "CUS-000001"}),
        (LlmResponse, RESPONSE | {"answer": "CUS-000001"}),
        (ToolCall, RESPONSE["tool_call"] | {"params": "CUS-000001"}),
    ],
)
def test_errors_hide_the_values(model: type[BaseModel], values: dict[str, Any]) -> None:
    with pytest.raises(ValidationError) as caught:
        model.model_validate(values)
    assert "CUS-000001" not in str(caught.value)


def test_fakes_come_in_order_and_every_call_is_recorded() -> None:
    saved: list[CallRecord] = []
    client = LlmClient(
        12, saved.append, fakes=fakes(RESPONSE_TOOL_CALL, RESPONSE_UNAVAILABLE, RESPONSE_ANSWER)
    )

    answers = [client.call(REQUEST_CHOOSE_SOURCE) for _ in range(3)]

    assert answers == [RESPONSE_TOOL_CALL, RESPONSE_UNAVAILABLE, RESPONSE_ANSWER]
    assert [(each.seq_no, each.status) for each in saved] == [
        (1, "ok"),
        (2, "unavailable"),
        (3, "ok"),
    ]
    assert saved[0].request_body == {
        "prompt": "볼 자료를 고른다.",
        "context": [],
        "output_schema": schema_to_send(REQUEST_CHOOSE_SOURCE),
    }
    assert saved[0].response_body == {"answer": None, "tool_call": RESPONSE["tool_call"]}
    assert saved[1].response_body is None


def test_missing_fake_is_an_error_and_not_a_real_call() -> None:
    saved: list[CallRecord] = []
    for client in (
        LlmClient(12, saved.append, fakes=fakes(RESPONSE_ANSWER, step="write_result")),
        LlmClient(12, saved.append, fakes=fakes()),
    ):
        with pytest.raises(LookupError, match="choose_source"):
            client.call(REQUEST_CHOOSE_SOURCE)
    assert saved == []


@pytest.mark.parametrize(
    "value",
    [
        "CUS-000001이 샀다",
        "고객CUS-LIVE-0001",
        "cus-000001",
        "고객 목록\nCUS-000001",
        "a\tCUS-LIVE-0001",
        {"text": json.dumps("x\nCUS-000001")},
        {"rows": [{"customer_id": 7}]},
        {"text": '{"customer_id": 7}'},
    ],
)
def test_customer_records_are_never_sent(value: Any, caplog: pytest.LogCaptureFixture) -> None:
    saved: list[CallRecord] = []
    client = LlmClient(12, saved.append, fakes=fakes(RESPONSE_ANSWER))
    request = REQUEST_CHOOSE_SOURCE.model_copy(update={"context": [value]})

    with pytest.raises(CustomerDataError) as caught:
        client.call(request)

    assert saved == []
    assert "choose_source" in caplog.text
    for text in (caplog.text, str(caught.value)):
        assert "cus-" not in text.lower() and "customer_id" not in text


def test_product_codes_are_not_customer_numbers() -> None:
    request = REQUEST_CHOOSE_SOURCE.model_copy(update={"context": ["PRD-00163 focus-group 니트"]})
    LlmClient(12, lambda _: None, fakes=fakes(RESPONSE_ANSWER)).call(request)


@pytest.mark.parametrize(
    ("cut", "statuses"),
    [
        (Cut(task="investigation"), ["unavailable"] * 3),
        (Cut(task="investigation", step="choose_source", from_call=3), ["ok", "ok", "unavailable"]),
        (Cut(task="investigation", step="write_result"), ["ok"] * 3),
        (Cut(task="chat"), ["ok"] * 3),
        (Cut(task="investigation", status="timeout", from_call=2), ["ok", "timeout", "timeout"]),
    ],
)
def test_cut_stops_only_the_chosen_calls(cut: Cut, statuses: list[str]) -> None:
    saved: list[CallRecord] = []
    client = LlmClient(12, saved.append, fakes=fakes(*[RESPONSE_ANSWER] * 3), cut=cut)
    assert [client.call(REQUEST_CHOOSE_SOURCE).status for _ in range(3)] == statuses
    assert [each.status for each in saved] == statuses


def test_settings_turn_on_fakes_and_cuts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "answers.json"
    answer = {"task": "investigation", "step": "choose_source", "response": RESPONSE}
    path.write_text(json.dumps([answer]), encoding="utf-8")
    monkeypatch.setenv("LLM_FAKE_ANSWERS", str(path))
    monkeypatch.delenv("LLM_CUT", raising=False)
    monkeypatch.delenv("TEST_MODE", raising=False)
    client = LlmClient.from_settings(12, lambda _: None)
    assert client.call(REQUEST_CHOOSE_SOURCE) == RESPONSE_TOOL_CALL

    monkeypatch.setenv("LLM_CUT", '{"task": "investigation"}')
    with pytest.raises(RuntimeError, match="TEST_MODE"):
        LlmClient.from_settings(12, lambda _: None)
    monkeypatch.setenv("TEST_MODE", "1")
    client = LlmClient.from_settings(12, lambda _: None)
    assert client.call(REQUEST_CHOOSE_SOURCE).status == "unavailable"


def test_wrong_cut_settings_are_refused() -> None:
    with pytest.raises(ValidationError):
        Cut.model_validate({"task": "investigation", "from": 4})
    with pytest.raises(ValueError, match="ok일 수 없다"):
        LlmClient(12, lambda _: None, cut=Cut(task="chat", status="ok"))


def test_fake_answer_must_fit_the_schema() -> None:
    schema: dict[str, Any] = {"type": "object", "required": ["verdict"]}
    request = REQUEST_CHOOSE_SOURCE.model_copy(update={"output_schema": schema})
    with pytest.raises(WrongFormat, match="verdict"):
        LlmClient(12, lambda _: None, fakes=fakes(RESPONSE_ANSWER)).call(request)


def test_another_run_is_an_error() -> None:
    with pytest.raises(ValueError, match="run_id"):
        LlmClient(13, lambda _: None, fakes=fakes(RESPONSE_ANSWER)).call(REQUEST_CHOOSE_SOURCE)


def test_prompt_version_comes_from_the_file(prompt_root: Path) -> None:
    prompt = prompts.read_prompt("investigation.plan")
    assert (prompt.version, prompt.text) == ("v3", "볼 자료를 고른다.")

    (prompt_root / "investigation.plan.md").write_text("v4\n고친 글\n", encoding="utf-8")
    with pytest.raises(ValueError, match="v4"):
        LlmClient(12, lambda _: None, fakes=fakes(RESPONSE_ANSWER)).call(REQUEST_CHOOSE_SOURCE)


@pytest.mark.parametrize("text", ["볼 자료를 고른다.", "v3", "v0\n글", "v3 초안\n글"])
def test_broken_prompt_files_are_refused(prompt_root: Path, text: str) -> None:
    (prompt_root / "broken.md").write_text(text, encoding="utf-8")
    with pytest.raises(ValueError, match="broken"):
        prompts.read_prompt("broken")
    with pytest.raises(ValueError, match="0개"):
        prompts.read_prompt("no_such")
