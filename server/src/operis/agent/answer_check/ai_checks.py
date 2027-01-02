"""AI로 하는 검사(3번 함께 겪은 일, 6번 단정)와, 여섯 검사를 모아 결과를 정하는 check_answer.

설계는 docs/tools/answer-check.md 2절. 볼 문장과 걸지는 코드가 정하고, AI는 문장마다 정해진 이름
하나만 고른다.
"""

import re
from collections.abc import Callable, Sequence
from typing import get_args

from pydantic import JsonValue

from operis.agent.answer_check.code_checks import _cited_rows, find_failures
from operis.agent.llm.prompts import read_prompt
from operis.contracts.answer_check import (
    AnswerCheckRequest,
    AnswerCheckResult,
    Failure,
    FixAction,
)
from operis.contracts.investigation_request import InvestigationReceipt
from operis.contracts.investigation_result import Sentence
from operis.contracts.llm_call import LlmRequest, LlmResponse
from operis.contracts.tool_result import ToolResult

_ALL_ACTIONS: list[FixAction] = list(get_args(FixAction))
# AI가 고르는 이름마다 이유와 고칠 방법. 지시문 answer_check.overclaim에 같은 이름이 있다.
OVERCLAIMS: dict[str, tuple[str, list[FixAction]]] = {
    "not_done": ("AI가 하지 않은 일을 했다고 말했습니다.", []),
    "depends_on_not_done": ("하지 않은 일을 했다고 말한 문장에 기대어 썼습니다.", []),
    "asserted": ("확인하지 못한 원인이나 앞일을 사실처럼 말했습니다.", _ALL_ACTIONS),
    # 이미 조회한 값과 다르게 말한 것이라 다시 조회하거나 미확인으로 둘 일이 아니다.
    "overstated": ("조회한 판정보다 세게 말했거나 방향을 반대로 말했습니다.", ["soften"]),
}
# docs/tools/tools.md 2절. 지시문 answer_check.find_tool에 같은 이름이 있다.
TOOLS = (
    "product_sales",
    "product_views",
    "stock",
    "price_changes",
    "other_promotions",
    "alternative_products",
    "company_documents",
    "past_cases",
)

# 질의응답은 물은 것만 보므로 일부러 보지 않은 것이 있다.
_LEFT_OUT = re.compile("보지 않았|확인하지 않|조회하지 않")
_NOT_SEEN = re.compile(f"확인하지 못|알 수 없|{_LEFT_OUT.pattern}")
_JUDGED = re.compile("(?:이유|원인으)로 보지 않")

_Call = Callable[[LlmRequest], LlmResponse]


class _NoAnswer(Exception):
    """AI가 답하지 않았거나, 모든 문장에 답하지 않았다."""


def check_answer(request: AnswerCheckRequest, *, run_id: int, call: _Call) -> AnswerCheckResult:
    """AI가 한 번이라도 답하지 않으면 not_checked다. 예외는 코드나 설정의 잘못이다."""
    failures = find_failures(request)
    # 볼 수 없는 문서가 든 답은 AI에게 다시 보내지 않는다.
    if not any(failure.check == "confidential" for failure in failures):
        try:
            failures += _shared_events(request, run_id, call)
            failures += _overclaims(request, run_id, call)
        except _NoAnswer:
            return AnswerCheckResult(result="not_checked", failures=None)
    return AnswerCheckResult(result="fail" if failures else "pass", failures=failures)


def _ask(
    run_id: int,
    call: _Call,
    step: str,
    labels: Sequence[str],
    sentences: dict[int, Sentence],
    *data: JsonValue,
) -> dict[int, str]:
    """문장마다 labels 가운데 하나를 받는다. 볼 문장이 없으면 AI를 부르지 않는다."""
    if not sentences:
        return {}
    prompt = read_prompt(f"answer_check.{step}")
    shown: list[JsonValue] = [
        {"index": index, **sentence.model_dump(mode="json", include={"text", "refs"})}
        for index, sentence in sentences.items()
    ]
    response = call(
        LlmRequest(
            task="answer_check",
            prompt_name=prompt.name,
            prompt_version=prompt.version,
            context=[{"sentences": shown}, *data],
            # 걸린 문장만 적게 하면 빠뜨린 문장이 통과로 보인다. 그래서 문장마다 꼭 채울 칸을 둔다.
            output_schema={
                "type": "object",
                "properties": {
                    str(index): {"type": "string", "enum": list(labels)} for index in sentences
                },
                "required": [str(index) for index in sentences],
                "additionalProperties": False,
            },
            run_id=run_id,
            step=step,
        )
    )
    answer = response.answer or {}
    chosen: dict[int, str] = {}
    for index in sentences:
        label = answer.get(str(index))
        if not isinstance(label, str) or label not in labels:
            raise _NoAnswer
        chosen[index] = label
    return chosen


def _shared_events(request: AnswerCheckRequest, run_id: int, call: _Call) -> list[Failure]:
    shared = {query.query_no for query in request.queries if _has_shared_event(query)}
    sentences = {
        index: sentence
        for index, sentence in enumerate(request.sentences)
        if any(ref.query_no in shared for ref in sentence.refs)
    }
    cited = {ref.query_no for sentence in sentences.values() for ref in sentence.refs}
    queries = [query for query in request.queries if query.query_no in cited]
    labels = _ask(
        run_id, call, "shared_event", ("cause", "not_cause"), sentences, _queries(queries)
    )
    return [
        Failure(
            sentence_index=index,
            check="shared_event",
            reason="두 그룹이 똑같이 겪은 일을 두 그룹이 달라진 이유로 말했습니다.",
            actions=["soften"],  # 조회는 이미 했고, 이유에서 빼면 된다
        )
        for index, label in labels.items()
        if label == "cause"
    ]


def _has_shared_event(query: ToolResult | InvestigationReceipt) -> bool:
    if not isinstance(query, ToolResult):
        return False
    # 저장된 조사는 shared_by_both가 None이라 '확인된 문제'가 있는지로 본다.
    return bool(query.shared_by_both) or any(
        (row.values or {}).get("confirmed_issues") for row in query.rows
    )


def _overclaims(request: AnswerCheckRequest, run_id: int, call: _Call) -> list[Failure]:
    sentences = dict(enumerate(request.sentences))
    labels = _ask(
        run_id,
        call,
        "overclaim",
        ("ok", *OVERCLAIMS),
        sentences,
        _queries(request.queries),
        # 설정안의 가설은 앞일을 말해도 된다. 설정안과 기록 초안만 다시 조회하지 않는다.
        {"is_draft": request.recorded_reasons is None},
    )
    found = {index: OVERCLAIMS[label] for index, label in labels.items() if label != "ok"}

    # 바로 뺄 문장은 더 묻지 않는다.
    removed = {index for index, (_, actions) in found.items() if not actions}
    not_seen = {
        index: sentence
        for index, sentence in sentences.items()
        if index not in removed and _says_not_seen(sentence, request)
    }
    for index, tool in _ask(run_id, call, "find_tool", ("none", *TOOLS), not_seen).items():
        # 찾은 조항이 물은 것에 맞는지는 코드가 알 수 없어, 문서는 찾아봤으면 걸지 않는다.
        if tool == "none" or (tool == "company_documents" and _searched_documents(request)):
            continue
        if tool == "stock" and _cites_unknown_stock(sentences[index], request):
            continue
        reason = f"볼 수 있는 도구({tool})가 있는데 이유 없이 확인하지 못했다고 말했습니다."
        if index in found:
            found[index] = (f"{found[index][0]} {reason}", _ALL_ACTIONS)
        else:
            found[index] = (reason, ["requery", "mark_unverified"])
    return [
        Failure(sentence_index=index, check="overclaim", reason=reason, actions=actions)
        for index, (reason, actions) in sorted(found.items())
    ]


def _says_not_seen(sentence: Sentence, request: AnswerCheckRequest) -> bool:
    # 이유를 적었으면 검사 2가 맞춰 본다. 다시 조회하지 않는 곳에서는 보지 않는다.
    if sentence.unverified_reason is not None or request.recorded_reasons is None:
        return False
    text = _JUDGED.sub("", sentence.text)
    if request.asker_role is not None and _LEFT_OUT.search(text):
        return False
    # 종류는 답을 쓰는 AI가 붙여 틀릴 수 있으므로 말로도 고른다.
    return sentence.kind == "unverified" or bool(_NOT_SEEN.search(text))


def _cites_unknown_stock(sentence: Sentence, request: AnswerCheckRequest) -> bool:
    """재고 기록이 없는 상품은 조회해도 stockouts가 None이라, 모른다고 쓰는 것이 맞다."""
    rows = _cited_rows(sentence, {query.query_no: query for query in request.queries})
    return any((row.values or {}).get("stockouts", []) is None for row in rows)


def _searched_documents(request: AnswerCheckRequest) -> bool:
    return any(
        isinstance(query, ToolResult)
        and query.status == "ok"
        and "search_texts" in query.conditions
        for query in request.queries
    )


def _queries(queries: Sequence[ToolResult | InvestigationReceipt]) -> JsonValue:
    return {"queries": [query.model_dump(mode="json") for query in queries]}
