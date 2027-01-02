"""걸린 문장 고치기. AI의 답은 정해 둔 가짜다. 진짜 AI가 잘 고치는지는 여기서 보지 않는다."""

from collections.abc import Collection
from datetime import datetime
from typing import Any, get_args

import pytest
from pydantic import ValidationError
from test_answer_check import (
    COMMISSION,
    answer,
    failed_query,
    saved_candidate,
    sentence,
)

from operis.agent.answer_check.ai_checks import TOOLS, check_answer
from operis.agent.answer_check.fix import fix_answer, nothing_left_text
from operis.agent.llm.client import LlmClient
from operis.agent.llm.prompts import read_prompt
from operis.agent.llm.rehearsal import Cut, FakeAnswer, FakeAnswers
from operis.contracts.answer_check import (
    AnswerCheckRequest,
    AnswerFixResult,
    Failure,
    FailureRecord,
    FixAction,
)
from operis.contracts.answer_check_fakes import (
    CHECK_BLOCKED,
    CHECK_FAILED,
    FIX_DONE,
    FIX_REQUERY,
    REQUEST_UNSUPPORTED,
)
from operis.contracts.investigation_result import UnverifiedReason
from operis.contracts.llm_call_fakes import RESPONSE_ANSWER
from operis.contracts.run_log import CallRecord
from operis.contracts.tool_result import KST, Gap
from operis.contracts.tool_result_fakes import (
    PRICE_CHANGES_NONE,
    PRODUCT_SALES_COMPARISON,
    PRODUCT_VIEWS_HOME_BANNER,
    STOCK_NON_PROMO,
)

SALES = (PRODUCT_SALES_COMPARISON.query_no, "total")
VIEWS = (PRODUCT_VIEWS_HOME_BANNER.query_no, "home_banner")
QUERIES = [PRODUCT_SALES_COMPARISON, PRODUCT_VIEWS_HOME_BANNER]
SOLD_LESS = sentence("비교 니트는 A그룹이 1,371원 적습니다.", "observed", SALES)
PRICE_BLAMED = sentence("비교 니트 가격이 올라서 덜 팔렸습니다.", "inferred")
REVERT_PRICE = sentence("그래서 가격을 되돌리는 것을 검토해 보세요.", "suggested_action")
MOVED = sentence("고객들이 옮겨 갔습니다.", "observed", SALES)
RIVAL = sentence("경쟁사 할인 때문입니다.", "inferred")
GAP = Gap(from_=datetime(2027, 1, 25, tzinfo=KST), to=datetime(2027, 1, 26, tzinfo=KST), arm="both")
STOCK_FAILED = failed_query(STOCK_NON_PROMO, "query_failed")
ALL_ACTIONS = ["requery", "soften", "mark_unverified"]


def problem(index: int, actions: list[Any], check: Any = "overclaim") -> Failure:
    return Failure(sentence_index=index, check=check, reason="걸린 이유", actions=actions)


def keep(text: str, *refs: tuple[int, str | None], leans_on: Collection[int] = ()) -> Any:
    """걸리지 않은 문장에 AI가 적는 것."""
    return {
        "text": text,
        "refs": [{"query_no": no, "row_key": key} for no, key in refs],
        "leans_on": list(leans_on),
    }


def rewrite(action: str, text: str | None, *refs: Any, **values: Any) -> Any:
    """걸린 문장에 AI가 적는 것."""
    more = {"kind": "observed", "unverified_reason": None} | values
    leans_on = more.pop("leans_on", ())
    return {"action": action, **keep(text or "", *refs, leans_on=leans_on), **more, "text": text}


def ok(count: int) -> Any:
    return ("overclaim", {str(index): "ok" for index in range(count)})


def client(*answers: tuple[str, Any], cut: Cut | None = None) -> tuple[LlmClient, list[CallRecord]]:
    fakes = [
        FakeAnswer(
            task="answer_check",
            step=step,
            response=RESPONSE_ANSWER.model_copy(update={"answer": given}),
        )
        for step, given in answers
    ]
    calls: list[CallRecord] = []
    return LlmClient(1, calls.append, fakes=FakeAnswers(fakes), cut=cut), calls


def run(
    request: AnswerCheckRequest,
    failures: list[Failure],
    *answers: tuple[str, Any],
    cut: Cut | None = None,
    requeried: Collection[int] | None = None,
) -> tuple[AnswerFixResult, list[CallRecord]]:
    ai, calls = client(*answers, cut=cut)
    result = fix_answer(request, failures, run_id=1, call=ai.call, requeried=requeried)
    assert AnswerFixResult.model_validate_json(result.model_dump_json()) == result
    if result.sentences is not None:
        assert len(result.sentences) == len(request.sentences)
    return result, calls


def texts(result: AnswerFixResult) -> list[str | None]:
    return [each and each.text for each in result.sentences or []]


def fields(calls: list[CallRecord], index: int) -> Any:
    """고치는 AI가 그 문장에 채울 칸의 형식."""
    schema: Any = calls[0].request_body["output_schema"]
    return schema["properties"][str(index)]["properties"]


# ---- 설계 3절의 예시 세 개를 검사부터 끝까지


def test_requery_finds_nothing_and_the_sentence_is_removed() -> None:
    request = answer(PRICE_BLAMED, REVERT_PRICE, SOLD_LESS, queries=QUERIES)
    ai, calls = client(
        ("overclaim", {"0": "asserted", "1": "ok", "2": "ok"}),
        (
            "fix",
            {
                "0": rewrite("requery", PRICE_BLAMED.text, kind="inferred"),
                "1": keep(REVERT_PRICE.text, leans_on=[0]),
                "2": keep(SOLD_LESS.text, SALES),
            },
        ),
        (
            "fix",
            {
                "0": rewrite("soften", None),
                "1": keep(REVERT_PRICE.text, leans_on=[0]),
                "2": keep(SOLD_LESS.text, SALES),
            },
        ),
        ok(1),
    )
    failures = check_answer(request, run_id=1, call=ai.call).failures
    assert failures is not None and {each.check for each in failures} == {
        "no_evidence",
        "overclaim",
    }
    first = fix_answer(request, failures, run_id=1, call=ai.call)
    assert first == AnswerFixResult(result="requery", requery=[0])

    # 부른 쪽이 가격을 조회해 더한다. 바뀐 적이 없었다.
    looked = request.model_copy(update={"queries": [*QUERIES, PRICE_CHANGES_NONE]})
    done = fix_answer(looked, failures, run_id=1, call=ai.call, requeried=first.requery)

    assert done.sentences == [None, None, SOLD_LESS]
    assert [(each.round, each.chosen_action, each.fixed_text) for each in done.records] == [
        (1, "requery", None),
        (1, "requery", None),
    ]
    assert [call.step for call in calls] == ["overclaim", "fix", "fix", "overclaim"]


@pytest.mark.parametrize(
    ("wrong", "fixed"),
    [
        (
            MOVED,
            rewrite(
                "soften",
                "비교 니트는 줄었습니다. 같은 고객이 옮겨 갔는지는 알 수 없습니다.",
                SALES,
            ),
        ),
        (
            RIVAL,
            rewrite("mark_unverified", "경쟁사의 영향은 확인하지 못했습니다.", kind="inferred"),
        ),
    ],
    ids=["약하게 말하기", "미확인으로 두기"],
)
def test_rewritten_sentence_is_checked_again(wrong: Any, fixed: Any) -> None:
    request = answer(SOLD_LESS, wrong, queries=QUERIES)
    ai, _ = client(
        ("overclaim", {"0": "ok", "1": "asserted"}),
        ("fix", {"0": keep(SOLD_LESS.text, SALES), "1": fixed}),
        ok(2),
        ("find_tool", {"1": "none"}),
    )
    failures = check_answer(request, run_id=1, call=ai.call).failures
    done = fix_answer(request, failures or [], run_id=1, call=ai.call)

    kind = "unverified" if wrong is RIVAL else "observed"
    assert texts(done) == [SOLD_LESS.text, fixed["text"]]
    assert done.sentences is not None and done.sentences[1] is not None
    assert done.sentences[1].kind == kind
    assert {each.fixed_text for each in done.records} == {fixed["text"]}


# ---- 바꾸는 범위


def test_other_sentences_stay_even_if_ai_rewrites_them() -> None:
    request = answer(SOLD_LESS, MOVED, queries=QUERIES)
    changed = {
        "0": keep("비교 니트는 A그룹이 1,400원이나 적습니다.", VIEWS),
        "1": rewrite("soften", "비교 니트는 줄었습니다.", SALES),
    }
    result, _ = run(request, [problem(1, ALL_ACTIONS)], ("fix", changed), ok(2))
    assert result.sentences is not None
    assert result.sentences[0] == SOLD_LESS
    assert texts(result)[1] == "비교 니트는 줄었습니다."


def test_leaning_sentence_can_be_rewritten() -> None:
    request = answer(PRICE_BLAMED, REVERT_PRICE, queries=QUERIES)
    changed = {
        "0": rewrite("soften", "비교 니트는 A그룹이 적습니다.", SALES),
        "1": keep("홈 배너를 함께 살펴보세요.", VIEWS, leans_on=[0]),
    }
    result, _ = run(request, [problem(0, ["soften"])], ("fix", changed), ok(2))
    assert result.sentences == [
        sentence("비교 니트는 A그룹이 적습니다.", "observed", SALES),
        sentence("홈 배너를 함께 살펴보세요.", "suggested_action", VIEWS),
    ]


def test_rewritten_leaning_sentence_keeps_its_reason() -> None:
    unseen = (STOCK_FAILED.query_no, None)
    base = "그래서 재고는 조회하지 못해 확인하지 못했습니다."
    leaning = sentence(base, "unverified", unseen, reason="query_failed")
    request = answer(PRICE_BLAMED, leaning, queries=[*QUERIES, STOCK_FAILED])
    changed = {
        "0": rewrite("soften", "비교 니트는 줄었습니다.", SALES),
        "1": keep("재고는 조회하지 못해 확인하지 못했습니다.", unseen, leans_on=[0]),
    }
    not_cause = ("shared_event", {"1": "not_cause"})
    result, _ = run(request, [problem(0, ["soften"])], ("fix", changed), not_cause, ok(2))
    assert result.sentences is not None and result.sentences[1] is not None
    assert result.sentences[1].text == "재고는 조회하지 못해 확인하지 못했습니다."
    assert result.sentences[1].unverified_reason == "query_failed"


def test_leaning_sentence_left_as_it_was_goes_with_its_base() -> None:
    request = answer(PRICE_BLAMED, REVERT_PRICE, MOVED, queries=QUERIES)
    changed = {
        "0": rewrite("soften", " "),  # 빈 글도 뺀 것으로 본다
        "1": keep(REVERT_PRICE.text, leans_on=[0]),
        "2": keep("비교 니트는 줄었습니다.", SALES, leans_on=[1]),
    }
    result, _ = run(request, [problem(0, ["soften"])], ("fix", changed), ok(1))
    # 2번은 1번에 기댔지만 새로 썼으므로 남는다.
    assert texts(result) == [None, None, "비교 니트는 줄었습니다."]


def test_sentence_the_ai_removes_counts_as_leaning() -> None:
    """진짜 AI가 기댄 문장을 빼라고 하면서 leans_on을 비워, 근거 없는 권유가 남았다."""
    request = answer(PRICE_BLAMED, REVERT_PRICE, SOLD_LESS, queries=QUERIES)
    changed = {
        "0": rewrite("soften", None),
        "1": keep(REVERT_PRICE.text) | {"text": None},
        "2": keep(SOLD_LESS.text, SALES),
    }
    failures = [problem(0, ["soften"])]
    result, _ = run(request, failures, ("fix", changed), ok(1), requeried=[0])
    assert result.sentences == [None, None, SOLD_LESS]


def test_failing_again_removes_the_sentence_and_everything_leaning_on_it() -> None:
    notice = sentence("행사는 아직 진행 중입니다.", "notice")
    request = answer(RIVAL, SOLD_LESS, MOVED, REVERT_PRICE, notice, queries=QUERIES)
    changed = {
        "0": rewrite("soften", None),
        "1": keep(SOLD_LESS.text, SALES),
        "2": rewrite("soften", "고객들이 옮겨 간 것이 분명합니다.", SALES),
        "3": keep("행사 구성을 다시 살펴보세요.", leans_on=[2]),
        "4": keep(notice.text, leans_on=[3]),
    }
    failures = [problem(0, ["soften"]), problem(2, ALL_ACTIONS)]
    result, calls = run(
        request,
        failures,
        ("fix", changed),
        ("overclaim", {"0": "ok", "1": "asserted", "2": "ok", "3": "ok"}),
        requeried=[0],
    )
    assert result.sentences == [None, SOLD_LESS, None, None, None]
    # 첫 문장이 빠져 번호가 하나씩 당겨졌어도 처음 받은 답의 번호로 적는다.
    assert result.records[-1] == FailureRecord(
        run_id=1,
        round=2,
        sentence_index=2,
        sentence_text="고객들이 옮겨 간 것이 분명합니다.",
        check_name="overclaim",
        reason="확인하지 못한 원인이나 앞일을 사실처럼 말했습니다.",
        chosen_action=None,
        fixed_text=None,
    )
    assert [(each.round, each.sentence_index) for each in result.records] == [
        (1, 0),
        (1, 2),
        (2, 2),
    ]
    assert [call.step for call in calls] == ["fix", "overclaim"]  # 세 번째로 고치지 않는다


def test_nothing_left_is_not_checked_again() -> None:
    request = answer(PRICE_BLAMED, queries=QUERIES)
    result, calls = run(
        request, [problem(0, ["soften"])], ("fix", {"0": rewrite("soften", None)}), requeried=[0]
    )
    assert result.sentences == [None]
    assert [call.step for call in calls] == ["fix"]


# ---- AI에게 묻지 않거나, 보여 주지 않는 답


def test_sentence_without_actions_is_removed_by_code() -> None:
    did = sentence("배너를 원래대로 바꿨습니다.", "notice")
    request = answer(did, SOLD_LESS, queries=QUERIES)
    # 같은 문장이 다른 검사에도 걸렸지만 바로 뺀다.
    failures = [problem(0, []), problem(0, ["soften"], "number_mismatch")]
    result, calls = run(request, failures, ok(1))
    assert result.sentences == [None, SOLD_LESS]
    assert [call.step for call in calls] == ["overclaim"]
    assert {(each.chosen_action, each.fixed_text) for each in result.records} == {(None, None)}


def test_removed_sentence_is_not_shown_to_the_fixing_ai() -> None:
    did = sentence("배너를 원래대로 바꿨습니다.", "notice")
    request = answer(did, MOVED, queries=QUERIES)
    _, calls = run(
        request,
        [problem(0, []), problem(1, ALL_ACTIONS)],
        ("fix", {"1": rewrite("soften", "비교 니트는 줄었습니다.", SALES)}),
        ok(1),
    )
    context: Any = calls[0].request_body["context"]
    assert context == [
        {
            "sentences": [
                {
                    "index": 1,
                    **MOVED.model_dump(mode="json"),
                    "problems": ["걸린 이유"],
                    "actions": ALL_ACTIONS,
                }
            ]
        },
        {"queries": [query.model_dump(mode="json") for query in QUERIES]},
    ]


@pytest.mark.parametrize("requeried", [None, [0]])
def test_hidden_document_blocks_the_answer(requeried: list[int] | None) -> None:
    """처음부터 걸렸을 때와, 다시 조회한 결과에 섞였을 때. 어느 쪽도 AI에게 보내지 않는다."""
    request = answer(PRICE_BLAMED, queries=[COMMISSION])
    failures = CHECK_BLOCKED.failures if requeried is None else [problem(0, ALL_ACTIONS)]
    result, calls = run(request, failures or [], requeried=requeried)
    assert (result.result, result.sentences, calls) == ("blocked", None, [])
    assert [(each.check_name, each.sentence_index) for each in result.records] == [
        ("confidential", None)
    ]


@pytest.mark.parametrize("step", ["fix", "overclaim"])
def test_no_answer_is_not_shown(step: str) -> None:
    request = answer(MOVED, queries=QUERIES)
    result, _ = run(
        request,
        [problem(0, ALL_ACTIONS)],
        ("fix", {"0": rewrite("soften", "비교 니트는 줄었습니다.", SALES)}),
        cut=Cut(task="answer_check", step=step),
    )
    assert result == AnswerFixResult(result="not_checked")


# ---- 고를 수 있는 방법과 이유


@pytest.mark.parametrize(
    ("given", "change", "requeried", "allowed"),
    [
        ([ALL_ACTIONS], {}, None, ALL_ACTIONS),
        # 여러 검사에 걸렸으면 모두 합친다. 숫자를 조회한 적이 없는 문장은 다시 조회해야 한다.
        ([["soften"], ALL_ACTIONS], {}, None, ALL_ACTIONS),
        ([["soften"], ["requery", "mark_unverified"]], {}, None, ALL_ACTIONS),
        # 조회해 보니 근거가 있으면 그 값에 맞게 고칠 수 있어야 한다.
        ([["requery", "mark_unverified"]], {}, [0], ["soften", "mark_unverified"]),
        # 조회하지 못했으면 이유를 적어 미확인으로 둔다.
        ([["requery", "mark_unverified"]], {}, [], ["mark_unverified"]),
        ([["requery", "mark_unverified"]], {}, [1], ["mark_unverified"]),
        (
            [["requery", "mark_unverified"]],
            {"recorded_reasons": ["query_limit"]},
            None,
            ["mark_unverified"],
        ),
        ([ALL_ACTIONS], {"recorded_reasons": ["stopped_early"]}, None, ALL_ACTIONS),
        ([ALL_ACTIONS], {"recorded_reasons": None}, None, ["soften", "mark_unverified"]),
    ],
)
def test_choosable_actions(
    given: list[Any], change: Any, requeried: list[int] | None, allowed: list[str]
) -> None:
    request = answer(PRICE_BLAMED, queries=QUERIES, **change)
    _, calls = run(
        request,
        [
            problem(0, actions, check)
            for actions, check in zip(given, ["number_mismatch", "overclaim"], strict=False)
        ],
        ("fix", {"0": rewrite(allowed[-1], " ")}),
        requeried=requeried,
    )
    assert fields(calls, 0)["action"]["enum"] == allowed


@pytest.mark.parametrize(
    ("queries", "recorded", "ref", "reason", "kept"),
    [
        ([STOCK_FAILED], [], (STOCK_FAILED.query_no, None), "query_failed", True),
        ([PRODUCT_SALES_COMPARISON], ["query_limit"], None, "query_limit", True),
        ([saved_candidate("stopped_early")], [], (7, "12/stockout"), "stopped_early", True),
        # 아래는 지어낸 이유다. 진짜 AI가 상관없는 조회의 빠진 기록을 이유로 적었다.
        ([PRODUCT_SALES_COMPARISON.model_copy(update={"gaps": [GAP]})], [], None, "missing", False),
        ([PRODUCT_SALES_COMPARISON], [], SALES, "query_failed", False),
        ([PRODUCT_SALES_COMPARISON], [], None, "query_limit", False),
        ([PRODUCT_SALES_COMPARISON], [], None, "stopped_early", False),
    ],
)
def test_reason_not_in_the_records_is_emptied(
    queries: list[Any], recorded: list[Any], ref: Any, reason: str, kept: bool
) -> None:
    """이유만 비우고 문장은 둔다. 볼 도구가 없는 일은 이유 없이 확인하지 못했다고 쓴다."""
    refs = [ref] if ref else []
    text = "경쟁사의 영향은 확인하지 못했습니다."
    fixed = rewrite("mark_unverified", text, *refs, unverified_reason=reason)
    others = [("find_tool", {"0": "none"}), ("shared_event", {"0": "not_cause"})]
    result, _ = run(
        answer(RIVAL, queries=queries, recorded_reasons=recorded),
        [problem(0, ALL_ACTIONS)],
        ("fix", {"0": fixed}),
        ok(1),
        *others,
    )
    assert result.sentences == [
        sentence(text, "unverified", *refs, reason=reason if kept else None)
    ]


def test_failed_sentence_is_removed_only_after_requery() -> None:
    request = answer(PRICE_BLAMED, REVERT_PRICE, queries=QUERIES)

    def nullable(requeried: list[int] | None) -> list[bool]:
        changed = {
            "0": rewrite("soften", "비교 니트는 줄었습니다.", SALES),
            "1": keep(REVERT_PRICE.text),
        }
        _, calls = run(
            request, [problem(0, ALL_ACTIONS)], ("fix", changed), ok(2), requeried=requeried
        )
        return ["null" in fields(calls, index)["text"]["type"] for index in (0, 1)]

    assert nullable(None) == [False, True]
    assert nullable([]) == [False, True]
    assert nullable([0]) == [True, True]


def test_kind_cannot_be_changed_to_skip_the_evidence_check() -> None:
    def kinds(wrong: Any) -> list[str]:
        _, calls = run(
            answer(wrong, queries=QUERIES),
            [problem(0, ["soften"])],
            ("fix", {"0": rewrite("soften", " ")}),
        )
        return fields(calls, 0)["kind"]["enum"]

    assert kinds(PRICE_BLAMED) == ["inferred", "observed"]
    assert kinds(REVERT_PRICE) == ["inferred", "observed", "suggested_action"]


def test_reason_is_kept_only_on_unverified() -> None:
    stock = failed_query(STOCK_NON_PROMO, "query_failed")
    request = answer(PRICE_BLAMED, MOVED, queries=[*QUERIES, stock])
    cited = (stock.query_no, None)
    changed = {
        "0": rewrite(
            "mark_unverified",
            "품절은 조회하지 못해 확인하지 못했습니다.",
            cited,
            unverified_reason="query_failed",
        ),
        "1": rewrite("soften", "비교 니트는 줄었습니다.", SALES, unverified_reason="query_failed"),
    }
    failures = [problem(0, ALL_ACTIONS), problem(1, ALL_ACTIONS)]
    not_cause = ("shared_event", {"0": "not_cause"})  # 재고는 두 그룹이 함께 겪은 일이다
    result, _ = run(request, failures, ("fix", changed), not_cause, ok(2))
    assert result.sentences == [
        sentence(
            "품절은 조회하지 못해 확인하지 못했습니다.", "unverified", cited, reason="query_failed"
        ),
        sentence("비교 니트는 줄었습니다.", "observed", SALES),
    ]


def test_prompt_explains_every_name() -> None:
    text = read_prompt("answer_check.fix").text
    names = [*get_args(FixAction), *TOOLS]
    assert [name for name in names if f"\n- {name}:" not in text] == []
    assert [name for name in get_args(UnverifiedReason) if name not in text] == []


# ---- 답이 비었을 때의 말과 계약


@pytest.mark.parametrize(
    ("tools", "looked"),
    [
        ([], ""),
        (["request_investigation"], ""),
        (["stock", "stock"], "재고는 살펴봤습니다. "),
        (["price_changes"], "가격 변경은 살펴봤습니다. "),
        (["product_views", "product_sales"], "상품별 결제액과 상세 조회는 살펴봤습니다. "),
        (
            ["stock", "product_sales", "past_cases"],
            "상품별 결제액, 재고와 과거 사례는 살펴봤습니다. ",
        ),
    ],
)
def test_nothing_left_text(tools: list[str], looked: str) -> None:
    assert nothing_left_text(tools) == (
        f"근거를 확인하지 못해 답하지 못했습니다. {looked}"
        "자세한 숫자는 대시보드에서 볼 수 있습니다."
    )


def test_every_tool_has_a_name_to_show() -> None:
    assert [tool for tool in TOOLS if "살펴봤습니다" not in nothing_left_text([tool])] == []


def test_fakes_are_what_the_code_returns() -> None:
    price = PRICE_CHANGES_NONE.model_copy(update={"query_no": 9})
    looked = REQUEST_UNSUPPORTED.model_copy(
        update={"queries": [*REQUEST_UNSUPPORTED.queries, price]}
    )
    failures = CHECK_FAILED.failures or []
    rival = keep(REQUEST_UNSUPPORTED.sentences[1].text)
    ask = {"0": rewrite("requery", PRICE_BLAMED.text), "1": rival}
    drop = {"0": rewrite("soften", None), "1": rival}
    none = ("find_tool", {"0": "none"})
    assert run(REQUEST_UNSUPPORTED, failures, ("fix", ask))[0] == FIX_REQUERY
    assert run(looked, failures, ("fix", drop), ok(1), none, requeried=[0])[0] == FIX_DONE


@pytest.mark.parametrize(
    "values",
    [
        {"result": "fixed"},
        {"result": "not_checked", "sentences": [None]},
        {"result": "requery"},
        {"result": "fixed", "sentences": [None], "requery": [0]},
    ],
)
def test_contradicting_fix_result_is_rejected(values: Any) -> None:
    with pytest.raises(ValidationError):
        AnswerFixResult(**values)
