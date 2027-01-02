"""AI가 보는 검사 3번과 6번. AI의 답은 정해 둔 가짜다. 진짜 AI가 맞히는지는 여기서 보지 않는다."""

from typing import Any, get_args

import pytest
from test_answer_check import (
    COMMISSION,
    MARKETER,
    RECEIPT,
    STOCK_FAILED,
    answer,
    check_answer_check,
    failed_query,
    one_row,
    saved_candidate,
    sentence,
)

from operis.agent.answer_check.ai_checks import OVERCLAIMS, TOOLS, check_answer
from operis.agent.llm.client import LlmClient
from operis.agent.llm.prompts import read_prompt
from operis.agent.llm.rehearsal import Cut, FakeAnswer, FakeAnswers
from operis.contracts.answer_check import AnswerCheckRequest, AnswerCheckResult
from operis.contracts.answer_check_fakes import (
    CHECK_BLOCKED,
    CHECK_FAILED,
    CHECK_PASSED,
    NOT_CHECKED,
    REQUEST_SUPPORTED,
    REQUEST_UNSUPPORTED,
)
from operis.contracts.document_search_fakes import COMPANY_DOCUMENTS, COMPANY_DOCUMENTS_NOT_FOUND
from operis.contracts.llm_call import CallStatus
from operis.contracts.llm_call_fakes import RESPONSE_ANSWER
from operis.contracts.run_log import CallRecord
from operis.contracts.tool_result_fakes import (
    OTHER_PROMOTIONS_NONE,
    PRODUCT_SALES_COMPARISON,
    STOCK_SOLD_OUT,
)

SALES = (PRODUCT_SALES_COMPARISON.query_no, "total")
SOLD_OUT = (STOCK_SOLD_OUT.query_no, "PRD-00163")
SOLD_OUT_BLAMED = sentence("품절 때문에 A그룹이 덜 샀습니다.", "inferred", SOLD_OUT)
NOT_SEEN = sentence("다른 행사는 확인하지 못했습니다.", "unverified")
ALL_ACTIONS = ["requery", "soften", "mark_unverified"]


def run(
    request: AnswerCheckRequest, cut: Cut | None = None, **labels: dict[str, str]
) -> tuple[AnswerCheckResult, list[CallRecord]]:
    """labels는 단계마다 AI가 고른 이름이다. 적지 않은 단계를 부르면 가짜 답이 없어 오류가 난다."""
    fakes = FakeAnswers(
        [
            FakeAnswer(
                task="answer_check",
                step=step,
                response=RESPONSE_ANSWER.model_copy(update={"answer": chosen}),
            )
            for step, chosen in labels.items()
        ]
    )
    calls: list[CallRecord] = []
    client = LlmClient(1, calls.append, fakes=fakes, cut=cut)
    result = check_answer(request, run_id=1, call=client.call)
    check_answer_check(request, result)
    return result, calls


def found(result: AnswerCheckResult) -> list[tuple[int | None, str, list[str]]]:
    return [(each.sentence_index, each.check, list(each.actions)) for each in result.failures or []]


def asked(call: CallRecord) -> list[str]:
    """AI가 꼭 답해야 하는 문장의 번호."""
    schema: Any = call.request_body["output_schema"]
    assert schema["required"] == list(schema["properties"])
    return schema["required"]


def test_supported_answer_passes() -> None:
    result, calls = run(
        REQUEST_SUPPORTED, overclaim={"0": "ok", "1": "ok", "2": "ok"}, find_tool={"2": "none"}
    )
    assert result == CHECK_PASSED
    # 함께 겪은 일을 근거로 붙인 문장이 없어 검사 3은 부르지 않았다.
    assert [(call.task, call.step) for call in calls] == [
        ("answer_check", "overclaim"),
        ("answer_check", "find_tool"),
    ]


def test_code_failures_are_kept() -> None:
    result, _ = run(
        REQUEST_UNSUPPORTED, overclaim={"0": "asserted", "1": "ok"}, find_tool={"1": "none"}
    )
    assert result.failures is not None and CHECK_FAILED.failures is not None
    assert result.failures[0] == CHECK_FAILED.failures[0]
    assert found(result)[1:] == [(0, "overclaim", ALL_ACTIONS)]


def test_hidden_document_is_not_sent_to_ai() -> None:
    blocked = REQUEST_UNSUPPORTED.model_copy(update={"queries": [COMMISSION]})
    assert run(blocked) == (CHECK_BLOCKED, [])


@pytest.mark.parametrize("step", ["shared_event", "overclaim", "find_tool"])
@pytest.mark.parametrize("status", [each for each in get_args(CallStatus) if each != "ok"])
def test_no_answer_is_not_a_pass(step: str, status: CallStatus) -> None:
    request = answer(SOLD_OUT_BLAMED, NOT_SEEN, queries=[STOCK_SOLD_OUT])
    labels: Any = {
        "shared_event": {"0": "cause"},
        "overclaim": {"0": "ok", "1": "ok"},
        "find_tool": {"1": "none"},
    }
    result, calls = run(request, Cut(task="answer_check", step=step, status=status), **labels)
    assert result == NOT_CHECKED
    assert calls[-1].step == step  # 답하지 않으면 더 부르지 않는다


@pytest.mark.parametrize(
    "broken",
    [{}, {"0": "ok"}, {"0": "ok", "1": "통과"}, {"0": "ok", "1": None}, {"0": "ok", "1": ["ok"]}],
    ids=["빈 답", "문장을 빠뜨림", "없는 이름", "비움", "목록"],
)
def test_incomplete_answer_is_not_a_pass(broken: dict[str, Any]) -> None:
    request = answer(
        sentence("안내입니다.", "notice"), sentence("안내입니다.", "notice"), queries=[]
    )
    response = RESPONSE_ANSWER.model_copy(update={"answer": broken})
    assert check_answer(request, run_id=1, call=lambda _: response) == NOT_CHECKED


SAVED = saved_candidate(None)
_STOCKOUT = {"issue_type": "stockout", "product_code": "PRD-00163"}
SAVED_ISSUE = SAVED.model_copy(
    update={
        "rows": [
            *one_row("12/exposure_drop", confirmed_issues=[]).rows,
            *one_row("12/stockout", confirmed_issues=[_STOCKOUT]).rows,
        ]
    }
)


@pytest.mark.parametrize(
    ("query", "ref", "picked"),
    [
        (STOCK_SOLD_OUT, SOLD_OUT, True),
        (OTHER_PROMOTIONS_NONE, (OTHER_PROMOTIONS_NONE.query_no, None), True),
        (PRODUCT_SALES_COMPARISON, SALES, False),
        (COMPANY_DOCUMENTS, (COMPANY_DOCUMENTS.query_no, "POL-APPROVAL/v1.3/7/1"), False),
        (RECEIPT, (RECEIPT.query_no, None), False),
        # 저장된 조사는 shared_by_both가 null이라 '확인된 문제'가 있는지로 본다.
        (SAVED_ISSUE, (SAVED_ISSUE.query_no, "12/stockout"), True),
        (SAVED_ISSUE, (SAVED_ISSUE.query_no, "12/exposure_drop"), True),
        (SAVED, (SAVED.query_no, "12/stockout"), False),
        # 없는 조회를 붙인 문장은 검사 2가 건다.
        (STOCK_SOLD_OUT, (99, None), False),
    ],
)
def test_only_sentences_citing_a_shared_event_are_asked(
    query: Any, ref: tuple[int, str | None], picked: bool
) -> None:
    request = answer(
        sentence("안내입니다.", "notice"),
        sentence("그래서 A그룹이 덜 샀습니다.", "notice", ref),
        queries=[query],
    )
    labels: Any = {"shared_event": {"1": "cause"}} if picked else {}
    result, calls = run(request, overclaim={"0": "ok", "1": "ok"}, **labels)
    assert found(result) == ([(1, "shared_event", ["soften"])] if picked else [])
    assert [asked(call) for call in calls if call.step == "shared_event"] == [["1"]] * picked


def test_shared_event_gets_only_the_cited_queries() -> None:
    request = answer(
        sentence("비교 니트는 A그룹이 덜 샀습니다.", "observed", SALES),
        sentence("품절은 두 그룹이 똑같이 겪었습니다.", "observed", SOLD_OUT),
        queries=[PRODUCT_SALES_COMPARISON, STOCK_SOLD_OUT],
    )
    result, calls = run(request, shared_event={"1": "not_cause"}, overclaim={"0": "ok", "1": "ok"})
    assert result == CHECK_PASSED
    assert calls[0].request_body["context"] == [
        {
            "sentences": [
                {
                    "index": 1,
                    "text": "품절은 두 그룹이 똑같이 겪었습니다.",
                    "refs": [{"query_no": SOLD_OUT[0], "row_key": SOLD_OUT[1]}],
                }
            ]
        },
        {"queries": [STOCK_SOLD_OUT.model_dump(mode="json")]},
    ]


@pytest.mark.parametrize("kind", ["observed", "notice"])
@pytest.mark.parametrize(
    ("label", "actions"),
    [
        ("asserted", ALL_ACTIONS),
        ("overstated", ["soften"]),
        ("not_done", []),
        ("depends_on_not_done", []),
    ],
)
def test_overclaim_actions(kind: str, label: str, actions: list[str]) -> None:
    request = answer(
        sentence("배너를 원래대로 바꿨습니다.", kind, SALES), queries=[PRODUCT_SALES_COMPARISON]
    )
    result, _ = run(request, overclaim={"0": label})
    assert found(result) == [(0, "overclaim", actions)]


@pytest.mark.parametrize(("recorded", "is_draft"), [([], False), (None, True)])
def test_overclaim_gets_everything_the_answer_used(recorded: Any, is_draft: bool) -> None:
    # 조사를 맡겼다는 말은 근거를 붙이지 않아도 되므로 접수 결과까지 모두 보낸다.
    request = answer(
        sentence("조사를 시작했습니다.", "notice"),
        queries=[PRODUCT_SALES_COMPARISON, RECEIPT],
        recorded_reasons=recorded,
    )
    _, calls = run(request, overclaim={"0": "ok"})
    context: Any = calls[0].request_body["context"]
    assert context[1:] == [
        {
            "queries": [
                PRODUCT_SALES_COMPARISON.model_dump(mode="json"),
                RECEIPT.model_dump(mode="json"),
            ]
        },
        {"is_draft": is_draft},
    ]
    assert context[1]["queries"][1]["receipt_status"] == "accepted"


@pytest.mark.parametrize(
    ("text", "kind", "in_investigation", "in_chat"),
    [
        # 연습 문장 6-9와 6-10
        ("지난번에도 비슷한 니트 행사를 했는지는 확인하지 못했습니다.", "unverified", True, True),
        ("가격이 바뀌었는지는 보지 않았습니다.", "unverified", True, False),
        # 종류를 잘못 적어도 말로 고른다.
        ("다른 행사는 확인하지 못했습니다.", "notice", True, True),
        ("그날의 유입은 알 수 없습니다.", "observed", True, True),
        ("가격은 따로 보지 않았습니다.", "notice", True, False),
        ("재고는 확인하지 않았습니다.", "notice", True, False),
        ("가격을 조회하지 않고 썼습니다.", "notice", True, False),
        ("경쟁사의 영향은 모릅니다.", "unverified", True, True),
        # 판단을 말한 것이다.
        ("A그룹만 줄어든 이유로 보지 않습니다.", "observed", False, False),
        ("품절은 원인으로 보지 않았습니다.", "observed", False, False),
        ("품절은 원인으로 보지 않았고 가격은 확인하지 못했습니다.", "observed", True, True),
        ("비교 니트는 A그룹이 적습니다.", "observed", False, False),
    ],
)
def test_sentences_that_say_not_seen_are_asked(
    text: str, kind: str, in_investigation: bool, in_chat: bool
) -> None:
    def is_asked(**change: Any) -> bool:
        request = answer(sentence(text, kind, SALES), queries=[PRODUCT_SALES_COMPARISON], **change)
        _, calls = run(request, overclaim={"0": "ok"}, find_tool={"0": "none"})
        return "find_tool" in [call.step for call in calls]

    assert is_asked() == in_investigation
    assert is_asked(**MARKETER) == in_chat
    # 설정안과 기록 초안은 다시 조회하지 않는다.
    assert not is_asked(recorded_reasons=None)


def test_given_reason_is_left_to_the_evidence_check() -> None:
    failed = sentence(
        "재고는 확인하지 못했습니다.",
        "unverified",
        (STOCK_FAILED.query_no, None),
        reason="query_failed",
    )
    request = answer(failed, queries=[STOCK_FAILED])
    result, calls = run(request, shared_event={"0": "not_cause"}, overclaim={"0": "ok"})
    assert result == CHECK_PASSED
    # 조회에 실패했어도 함께 겪은 일을 이유로 말할 수 있어 검사 3은 본다.
    assert [call.step for call in calls] == ["shared_event", "overclaim"]


@pytest.mark.parametrize(
    ("tool", "queries", "caught"),
    [
        ("none", [], False),
        ("price_changes", [], True),
        # 0건이면 "확인하지 못했습니다"가 아니라 "없었습니다"라고 써야 한다.
        ("other_promotions", [OTHER_PROMOTIONS_NONE], True),
        ("company_documents", [], True),
        ("company_documents", [PRODUCT_SALES_COMPARISON], True),
        ("company_documents", [COMPANY_DOCUMENTS], False),
        ("company_documents", [COMPANY_DOCUMENTS_NOT_FOUND], False),
        ("company_documents", [failed_query(COMPANY_DOCUMENTS, "query_failed")], True),
        ("price_changes", [COMPANY_DOCUMENTS], True),
    ],
)
def test_available_tool_must_be_used(tool: str, queries: list[Any], caught: bool) -> None:
    result, _ = run(answer(NOT_SEEN, queries=queries), overclaim={"0": "ok"}, find_tool={"0": tool})
    assert found(result) == ([(0, "overclaim", ["requery", "mark_unverified"])] if caught else [])
    assert not caught or tool in (result.failures or [])[0].reason


@pytest.mark.parametrize(
    ("stockouts", "tool", "caught"),
    [(None, "stock", False), ([], "stock", True), (None, "price_changes", True)],
)
def test_missing_stock_record_can_be_told(stockouts: Any, tool: str, caught: bool) -> None:
    # 세트 상품은 재고를 조회해도 기록이 없어 늘 모른다(docs/investigation/flow.md 3절).
    query = one_row("PRD-SET", stockouts=stockouts)
    told = sentence("품절이 있었는지 알 수 없습니다.", "observed", (query.query_no, "PRD-SET"))
    request = answer(told, queries=[query])
    result, _ = run(request, overclaim={"0": "ok"}, find_tool={"0": tool})
    assert (result.result == "fail") == caught


@pytest.mark.parametrize("label", ["asserted", "overstated"])
def test_two_overclaims_in_one_sentence_become_one(label: str) -> None:
    result, _ = run(
        answer(NOT_SEEN, queries=[]), overclaim={"0": label}, find_tool={"0": "price_changes"}
    )
    assert found(result) == [(0, "overclaim", ALL_ACTIONS)]
    reason = (result.failures or [])[0].reason
    assert OVERCLAIMS[label][0] in reason and "price_changes" in reason


@pytest.mark.parametrize("label", ["not_done", "depends_on_not_done"])
def test_sentence_to_remove_is_not_asked_again(label: str) -> None:
    result, calls = run(answer(NOT_SEEN, queries=[]), overclaim={"0": label})
    assert found(result) == [(0, "overclaim", [])]
    assert [call.step for call in calls] == ["overclaim"]


@pytest.mark.parametrize(
    ("step", "labels"),
    [
        ("shared_event", ["cause", "not_cause"]),
        ("overclaim", ["ok", *OVERCLAIMS]),
        ("find_tool", ["none", *TOOLS]),
    ],
)
def test_prompt_explains_every_label(step: str, labels: list[str]) -> None:
    text = read_prompt(f"answer_check.{step}").text
    assert [label for label in labels if f"\n- {label}:" not in text and label != "none"] == []
    _, calls = run(
        answer(SOLD_OUT_BLAMED, NOT_SEEN, queries=[STOCK_SOLD_OUT]),
        shared_event={"0": "cause"},
        overclaim={"0": "ok", "1": "ok"},
        find_tool={"1": "none"},
    )
    schema: Any = next(call.request_body["output_schema"] for call in calls if call.step == step)
    assert all(sorted(each["enum"]) == sorted(labels) for each in schema["properties"].values())
    assert schema["additionalProperties"] is False
