"""걸린 문장을 AI가 고치게 하고 한 번 더 검사한다. 설계는 docs/tools/answer-check.md 3절."""

from collections.abc import Callable, Collection, Iterable, Mapping
from typing import Literal, get_args

from pydantic import BaseModel, JsonValue

from operis.agent.answer_check.ai_checks import check_answer
from operis.agent.answer_check.code_checks import _hidden_document, _reason_problem
from operis.agent.llm.prompts import read_prompt
from operis.contracts.answer_check import (
    AnswerCheckRequest,
    AnswerFixResult,
    Failure,
    FailureRecord,
    FixAction,
)
from operis.contracts.investigation_result import Ref, Sentence, SentenceKind, UnverifiedReason
from operis.contracts.llm_call import LlmRequest, LlmResponse

# 답이 비었을 때 살펴본 자료를 말하는 이름. docs/tools/tools.md 2절, docs/chat/chat-agent.md 6절
_LOOKED_AT = {
    "product_sales": "상품별 결제액",
    "product_views": "상세 조회",
    "stock": "재고",
    "price_changes": "가격 변경",
    "other_promotions": "다른 행사",
    "alternative_products": "대안 상품",
    "company_documents": "사내 문서",
    "past_cases": "과거 사례",
    "saved_results": "저장된 결과",
}


class _Written(BaseModel):
    """AI가 문장마다 적은 것. action부터는 걸린 문장에만 있다."""

    text: str | None
    refs: list[Ref]
    leans_on: set[int]
    action: FixAction | None = None
    kind: SentenceKind | None = None
    unverified_reason: UnverifiedReason | None = None


def fix_answer(
    request: AnswerCheckRequest,
    failures: list[Failure],
    *,
    run_id: int,
    call: Callable[[LlmRequest], LlmResponse],
    requeried: Collection[int] | None = None,
) -> AnswerFixResult:
    """check_answer가 fail일 때 그 failures를 그대로 넣어 부른다.

    결과가 requery이면 그 문장들의 자료를 조회해 queries에 더하고, 같은 failures와 함께 requeried에
    그 번호들을 넣어 한 번 더 부른다. 조회할 수 없으면 빈 목록을 넣는다. requeried를 넣으면 다시
    조회하기를 고르지 못한다.
    """
    # 다시 조회한 결과에 볼 수 없는 문서가 섞였을 수도 있어, AI에게 보내기 전에 여기서도 본다.
    if hidden := _hidden_document(request):
        failure = Failure(sentence_index=None, check="confidential", reason=hidden, actions=[])
        return AnswerFixResult(result="blocked", records=[_record(run_id, 1, failure)])

    choices = _choices(request, failures, requeried)
    written: dict[int, _Written] = {}
    if any(choices.values()):  # 모두 코드가 뺄 문장이면 AI에게 고칠 것이 없다
        answer = call(_fix_request(request, failures, choices, requeried or (), run_id)).answer
        if answer is None:
            return AnswerFixResult(result="not_checked")
        written = {int(key): _Written.model_validate(value) for key, value in answer.items()}
    if requery := [index for index, new in written.items() if new.action == "requery"]:
        return AnswerFixResult(result="requery", requery=requery)

    leans_on = {index: new.leans_on for index, new in written.items()}
    sentences = _apply(request, choices, written, leans_on)
    records: list[FailureRecord] = []
    for failure in failures:
        if (index := failure.sentence_index) is None:
            continue
        action = written[index].action if index in written else None
        if index in (requeried or ()):
            action = "requery"  # 조회한 뒤에 고른 방법보다, 다시 조회했다는 것을 남긴다
        new = sentences[index]
        records.append(
            _record(run_id, 1, failure, index, request.sentences[index], action, new and new.text)
        )

    kept = [(index, sentence) for index, sentence in enumerate(sentences) if sentence]
    if kept:
        rest = request.model_copy(update={"sentences": [sentence for _, sentence in kept]})
        again = check_answer(rest, run_id=run_id, call=call).failures
        if again is None:
            return AnswerFixResult(result="not_checked")
        failed: set[int] = set()
        for failure in again:
            if failure.sentence_index is None:
                continue
            # 문장을 빼면 번호가 당겨지므로 처음 받은 답의 번호로 되돌린다.
            index, sentence = kept[failure.sentence_index]
            failed.add(index)
            records.append(_record(run_id, 2, failure, index, sentence))
        for index in _with_leaning(failed, leans_on):
            sentences[index] = None
    return AnswerFixResult(result="fixed", sentences=sentences, records=records)


def nothing_left_text(tools: Iterable[str]) -> str:
    """문장이 모두 빠졌을 때 보여 줄 말. tools는 이번에 조회해 결과를 받은 도구의 이름이다."""
    used = set(tools)
    names = [name for tool, name in _LOOKED_AT.items() if tool in used]
    looked = ""
    if names:
        last = names.pop()
        if names:
            last = f"{', '.join(names)}{_josa(names[-1], '과와')} {last}"
        looked = f"{last}{_josa(last, '은는')} 살펴봤습니다. "
    return (
        "근거를 확인하지 못해 답하지 못했습니다. "
        f"{looked}자세한 숫자는 대시보드에서 볼 수 있습니다."
    )


def _josa(word: str, pair: str) -> str:
    """받침이 있으면 앞의 것, 없으면 뒤의 것."""
    return pair[(ord(word[-1]) - ord("가")) % 28 == 0]


def _choices(
    request: AnswerCheckRequest, failures: list[Failure], requeried: Collection[int] | None
) -> dict[int, list[FixAction]]:
    """걸린 문장마다 고를 수 있는 방법. 비었으면 AI에게 묻지 않고 코드가 뺀다."""
    can_requery = requeried is None and "query_limit" not in (
        # None은 다시 조회하지 않는 곳(설정안, 기록 초안)이다.
        request.recorded_reasons if request.recorded_reasons is not None else ["query_limit"]
    )
    by_sentence: dict[int, list[list[FixAction]]] = {}
    for failure in failures:
        if failure.sentence_index is not None:
            by_sentence.setdefault(failure.sentence_index, []).append(failure.actions)

    choices: dict[int, list[FixAction]] = {}
    for index, given in sorted(by_sentence.items()):
        # 하나라도 바로 뺄 것이면 뺀다. 아니면 걸린 검사들이 준 방법을 모두 고를 수 있다.
        allowed = {action for actions in given for action in actions} if all(given) else set()
        if "requery" in allowed and not can_requery:
            allowed.remove("requery")
            if index in (requeried or ()):
                allowed.add("soften")  # 조회해 보니 근거가 있으면 찾은 값에 맞게 고쳐야 한다
        choices[index] = [action for action in get_args(FixAction) if action in allowed]
    return choices


def _fix_request(
    request: AnswerCheckRequest,
    failures: list[Failure],
    choices: dict[int, list[FixAction]],
    requeried: Collection[int],
    run_id: int,
) -> LlmRequest:
    prompt = read_prompt("answer_check.fix")
    shown: list[JsonValue] = []
    properties: dict[str, JsonValue] = {}
    for index, sentence in enumerate(request.sentences):
        fields: dict[str, JsonValue] = {
            # 기댄 문장인지 먼저 정한 뒤에 글을 쓰게 한다.
            "leans_on": {"type": "array", "items": {"type": "integer"}},
            "text": {"type": ["string", "null"]},
            "refs": {"type": "array", "items": Ref.model_json_schema()},
        }
        entry: dict[str, JsonValue] = {"index": index, **sentence.model_dump(mode="json")}
        if index in choices:
            if not choices[index]:
                continue
            entry["problems"] = [each.reason for each in failures if each.sentence_index == index]
            entry["actions"] = [*choices[index]]
            if index not in requeried:  # 걸린 문장은 조회해 본 뒤에만 뺄 수 있다
                fields["text"] = {"type": "string", "minLength": 1}
            fields = {
                "action": {"type": "string", "enum": [*choices[index]]},
                **fields,
                # 근거를 보지 않는 종류로 바꿔 검사를 빠져나가지 못하게 한다.
                "kind": {
                    "type": "string",
                    "enum": [*sorted({"observed", "inferred", sentence.kind})],
                },
                "unverified_reason": {"enum": [*get_args(UnverifiedReason), None]},
            }
        shown.append(entry)
        # 문장마다 꼭 채울 칸을 둬, 기댄 문장을 빠뜨리지 않고 하나씩 보게 한다.
        properties[str(index)] = {
            "type": "object",
            "properties": fields,
            "required": [*fields],
            "additionalProperties": False,
        }
    return LlmRequest(
        task="answer_check",
        prompt_name=prompt.name,
        prompt_version=prompt.version,
        context=[
            {"sentences": shown},
            {"queries": [query.model_dump(mode="json") for query in request.queries]},
        ],
        output_schema={
            "type": "object",
            "properties": properties,
            "required": [*properties],
            "additionalProperties": False,
        },
        run_id=run_id,
        step="fix",
    )


def _apply(
    request: AnswerCheckRequest,
    choices: Mapping[int, list[FixAction]],
    written: Mapping[int, _Written],
    leans_on: Mapping[int, set[int]],
) -> list[Sentence | None]:
    """걸린 문장과 거기에 기댄 문장만 AI가 쓴 것으로 바꾼다. 나머지는 받은 그대로 둔다."""
    sentences = request.sentences
    # AI가 기댄 문장을 빼라고 하면서 leans_on을 비울 때가 있어, 빼라고 한 문장도 기댄 것으로 본다.
    start = {index for index, new in written.items() if index in choices or new.text is None}
    changed = _with_leaning(start, leans_on)
    fixed: list[Sentence | None] = [
        None
        if choices.get(index) == []
        else _rewrite(sentence, written[index], request)
        if index in changed
        else sentence
        for index, sentence in enumerate(sentences)
    ]
    # 앞 문장은 뺐는데 기댄 문장을 그대로 뒀으면, 근거 없는 말이 남으므로 함께 뺀다.
    gone = {index for index in changed if fixed[index] is None}
    same = {
        index: leans_on[index]
        for index in changed
        if (new := fixed[index]) and new.text == sentences[index].text
    }
    for index in _with_leaning(gone, same):
        fixed[index] = None
    return fixed


def _rewrite(sentence: Sentence, new: _Written, request: AnswerCheckRequest) -> Sentence | None:
    if not (text := (new.text or "").strip()):
        return None
    if new.action is None:  # 기댄 문장은 글과 근거만 고친다
        return sentence.model_copy(update={"text": text, "refs": new.refs})
    kind = "unverified" if new.action == "mark_unverified" else new.kind or sentence.kind
    if kind != "unverified":
        return Sentence(text=text, kind=kind, refs=new.refs, unverified_reason=None)
    fixed = Sentence(text=text, kind=kind, refs=new.refs, unverified_reason=new.unverified_reason)
    # 조회한 기록과 맞지 않는 이유는 비운다. 볼 도구가 있었으면 다시 검사할 때 검사 6이 잡는다.
    queries = {query.query_no: query for query in request.queries}
    if _reason_problem(fixed, queries, request.recorded_reasons or []):
        return fixed.model_copy(update={"unverified_reason": None})
    return fixed


def _with_leaning(start: set[int], leans_on: Mapping[int, set[int]]) -> set[int]:
    """start와, 거기에 기대어 쓴 문장. 건너서 기댄 것도 넣는다."""
    found = set(start)
    while more := {index for index, bases in leans_on.items() if bases & found} - found:
        found |= more
    return found


def _record(
    run_id: int,
    round_: Literal[1, 2],
    failure: Failure,
    index: int | None = None,
    sentence: Sentence | None = None,
    action: FixAction | None = None,
    fixed_text: str | None = None,
) -> FailureRecord:
    return FailureRecord(
        run_id=run_id,
        round=round_,
        sentence_index=index,
        sentence_text=sentence and sentence.text,
        check_name=failure.check,
        reason=failure.reason,
        chosen_action=action,
        fixed_text=fixed_text,
    )
