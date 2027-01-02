"""원인 조사의 순서. 단계는 docs/investigation/flow.md 2절, 값은 state.md 1절.

지금은 시작 자료, 후보, 조회, 정리, 결과 쓰기만 있다. 빠뜨린 것 확인(7번), 반대 근거(8번), 근거를
채우는 규칙, 답변 검사(10번)는 아직 없다.
"""

import logging
import operator
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Annotated, Any, Literal, Protocol, TypedDict

from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, JsonValue, ValidationError

from operis.agent.investigation.answers import (
    Candidates,
    Judgement,
    WrittenResult,
)
from operis.agent.investigation.tools import TOOLS, Scenario
from operis.agent.llm.prompts import read_prompt
from operis.contracts.investigation_result import (
    FAILED,
    CounterEvidence,
    Evidence,
    Hypothesis,
    InvestigationResult,
    StopReason,
    SuggestedAction,
)
from operis.contracts.investigation_start import InvestigationStart
from operis.contracts.llm_call import LlmRequest, LlmResponse, ToolCall
from operis.contracts.tool_result import KST, ToolResult

logger = logging.getLogger(__name__)

MAX_QUERIES = 12

# 네 후보의 이름과, AI가 빠뜨렸을 때 넣을 예상(flow.md 3절)
_KNOWN = {
    "exposure_drop": ("볼 기회 감소", "비행사 상품의 홈 배너 상세 조회가 A에서만 줄었을 것"),
    "stockout": ("품절", "줄어든 상품의 사이즈가 매출이 줄기 전부터 품절이었을 것"),
    "price_change": ("가격 변경", "줄어든 상품의 가격이나 할인율이 매출이 줄기 전에 바뀌었을 것"),
    "other_promo": ("다른 행사", "줄어든 상품이 같은 기간에 다른 행사에도 들었을 것"),
}


class SaveQuery(Protocol):
    """조회할 때마다 부른다. agent는 DB에 연결하지 않으므로 worker가 넘긴다."""

    def __call__(
        self,
        *,
        source: str,
        params: Mapping[str, JsonValue],
        selection_reason: str,
        result: ToolResult,
        duration_ms: int,
    ) -> None: ...


@dataclass(frozen=True)
class Query:
    source: str
    params: Mapping[str, JsonValue]
    reason: str
    result: ToolResult


class State(TypedDict):
    expected: dict[str, tuple[str, str]]  # 후보마다 이름과 예상. 자료를 본 뒤에는 바꾸지 않는다.
    queries: Annotated[list[Query], operator.add]
    next_query: ToolCall | None
    hypotheses: list[Hypothesis]
    wants_stop: bool
    result: InvestigationResult | None


class _NoAnswer(Exception):
    """AI가 쓸 수 있는 답을 주지 않았다. 조사를 failed로 끝낸다."""


def investigate(
    scenario: Scenario,
    start: InvestigationStart,
    *,
    run_id: int,
    call: Callable[[LlmRequest], LlmResponse],
    save_query: SaveQuery,
) -> InvestigationResult:
    """AI가 답하지 않으면 FAILED를 준다. 예외는 코드나 설정의 잘못이다."""
    steps = _Steps(scenario, start, run_id, call, save_query)
    graph = StateGraph(State)
    graph.add_node("read_start", steps.read_start)
    graph.add_node("set_hypotheses", steps.set_hypotheses)
    graph.add_node("choose_source", steps.choose_source)
    graph.add_node("query", steps.query)
    graph.add_node("judge", steps.judge)
    graph.add_node("write_result", steps.write_result)
    graph.add_edge(START, "read_start")
    graph.add_edge("read_start", "set_hypotheses")
    graph.add_edge("set_hypotheses", "choose_source")
    graph.add_conditional_edges("choose_source", _after_choice)
    graph.add_edge("query", "judge")
    graph.add_conditional_edges("judge", _after_judge)
    graph.add_edge("write_result", END)
    empty: State = {
        "expected": {},
        "queries": [],
        "next_query": None,
        "hypotheses": [],
        "wants_stop": False,
        "result": None,
    }
    try:
        # 조회 한 번에 세 단계를 지난다.
        end = graph.compile().invoke(empty, {"recursion_limit": MAX_QUERIES * 3 + 10})
    except _NoAnswer as error:
        logger.warning("AI가 답하지 않아 조사를 멈춤: %s", error)
        return FAILED
    return end["result"]


def _after_choice(state: State) -> Literal["query", "write_result"]:
    return "query" if state["next_query"] else "write_result"


def _spent(state: State) -> bool:
    return len(state["queries"]) >= MAX_QUERIES


def _after_judge(state: State) -> Literal["choose_source", "write_result"]:
    if state["wants_stop"] or _spent(state):
        return "write_result"
    return "choose_source"


class _Steps:
    def __init__(
        self,
        scenario: Scenario,
        start: InvestigationStart,
        run_id: int,
        call: Callable[[LlmRequest], LlmResponse],
        save_query: SaveQuery,
    ) -> None:
        self._scenario: Scenario = scenario
        self._start = start
        self._run_id = run_id
        self._call = call
        self._save_query = save_query

    def read_start(self, state: State) -> dict[str, Any]:
        """많이 줄어든 상품을 먼저 본다. 비교 상품은 합쳐야 보이므로 따로 조회한다."""
        period: dict[str, JsonValue] = {
            "period_from": self._start.starts_at.date().isoformat(),
            "period_to": self._start.check.target_date.isoformat(),
        }
        groups = {"non_promo": "많이 줄어든 상품을 찾음", "comparison": "비교 상품의 합계를 봄"}
        return {
            "queries": [
                self._run_tool(query_no, "product_sales", {"product_group": group} | period, reason)
                for query_no, (group, reason) in enumerate(groups.items(), start=1)
            ]
        }

    def set_hypotheses(self, state: State) -> dict[str, Any]:
        answer = self._ask("hypotheses", Candidates, self._known(state))
        found = {each.hypothesis_code: (each.label, each.expected) for each in answer.hypotheses}
        # 네 후보의 이름은 날마다 같아야 한다.
        known = {
            code: (label, found.get(code, (label, expected))[1])
            for code, (label, expected) in _KNOWN.items()
        }
        return {"expected": known | {code: found[code] for code in found if code not in known}}

    def choose_source(self, state: State) -> dict[str, Any]:
        left = MAX_QUERIES - len(state["queries"])
        response = self._request(
            "choose_source",
            {"type": "object"},
            [*self._known(state), {"남은 조회 횟수": left}],
            tools=list(TOOLS),
        )
        if response.tool_call is None:
            if not state["hypotheses"]:
                raise _NoAnswer("choose_source: 아무것도 조회하지 않고 멈춤")
            # 도구 대신 답을 쓴 것은 더 볼 자료가 없다는 뜻으로 본다. 정리한 후보를 버리지 않는다.
            return {"next_query": None, "wants_stop": True}
        return {"next_query": response.tool_call}

    def query(self, state: State) -> dict[str, Any]:
        chosen = state["next_query"]
        assert chosen is not None
        query_no = len(state["queries"]) + 1
        return {"queries": [self._run_tool(query_no, chosen.name, chosen.params, chosen.reason)]}

    def judge(self, state: State) -> dict[str, Any]:
        answer = self._ask("judge", Judgement, self._known(state))
        judged = {each.hypothesis_code: each for each in answer.hypotheses}
        before = {each.hypothesis_code: each for each in state["hypotheses"]}
        hypotheses: list[Hypothesis] = []
        for code, (label, expected) in state["expected"].items():
            if (each := judged.get(code)) is None:
                # 이번에 빠뜨린 후보는 앞에서 정한 상태를 지킨다.
                kept = before.get(code)
                if kept is None or kept.unverified_reason == "stopped_early":
                    kept = _not_judged(code, label, expected, _spent(state))
                hypotheses.append(kept)
                continue
            try:
                hypotheses.append(Hypothesis(label=label, expected=expected, **each.model_dump()))
            except ValidationError as error:
                raise _NoAnswer(f"judge: {error}") from None
        return {"hypotheses": hypotheses, "wants_stop": answer.wants_stop}

    def write_result(self, state: State) -> dict[str, Any]:
        # 네 후보는 볼 수 있는 도구가 있다. 이유 없는 미확인은 도구가 없는 후보만 쓸 수 있다.
        hypotheses = [
            _not_judged(each.hypothesis_code, each.label, each.expected, _spent(state)).model_copy(
                update={"confirmed_issues": each.confirmed_issues}
            )
            if each.hypothesis_code in _KNOWN
            and each.status == "unverified"
            and each.unverified_reason is None
            else each
            for each in state["hypotheses"]
        ]
        state = {**state, "hypotheses": hypotheses}
        action = self._suggested_action(state)
        written = self._ask(
            "write_result", WrittenResult, [*self._known(state), {"suggested_action": action}]
        )
        try:
            result = InvestigationResult(
                stop_reason=_stop_reason(state),
                hypotheses=state["hypotheses"],
                sentences=written.sentences,
                suggested_action=action,
                open_questions=[each for each in written.open_questions if each.strip()],
                confidential_docs=_confidential(written, state),
            )
        except ValidationError as error:
            raise _NoAnswer(f"write_result: {error}") from None
        return {"hypotheses": hypotheses, "result": result}

    def _suggested_action(self, state: State) -> SuggestedAction:
        """flow.md 5절의 표를 위에서부터 본다."""
        issues = {
            issue.issue_type for each in state["hypotheses"] for issue in each.confirmed_issues
        }
        day = self._start.check.target_date
        if issues & {"stockout", "price_error"} or any(
            _is_missing(each.result, day) for each in state["queries"]
        ):
            return "request_check"
        last_day = (self._start.ends_at - timedelta(days=1)).astimezone(KST).date()
        if issues or day >= last_day:
            return "note_for_later"
        return "keep_watching"

    def _run_tool(
        self, query_no: int, source: str, params: Mapping[str, JsonValue], reason: str
    ) -> Query:
        started = time.monotonic()
        result = TOOLS[source](
            self._scenario, self._start.as_of, self._start.experiment_id, query_no, params
        )
        self._save_query(
            source=source,
            params=params,
            selection_reason=reason,
            result=result,
            duration_ms=round((time.monotonic() - started) * 1000),
        )
        return Query(source, params, reason, result)

    def _known(self, state: State) -> list[Any]:
        """AI에게 줄 자료. 조회한 결과는 줄이지 않고 모두 넣는다."""
        start = self._start.model_dump(mode="json", exclude={"experiment_id"})
        if state["hypotheses"]:
            hypotheses = [each.model_dump(mode="json") for each in state["hypotheses"]]
        else:
            hypotheses = [
                {"hypothesis_code": code, "label": label, "expected": expected}
                for code, (label, expected) in state["expected"].items()
            ]
        queries = [
            {
                "source": each.source,
                "reason": each.reason,
                "result": each.result.model_dump(mode="json"),
            }
            for each in state["queries"]
        ]
        return [{"start": start}, {"hypotheses": hypotheses}, {"queries": queries}]

    def _ask[A: BaseModel](self, step: str, form: type[A], context: list[JsonValue]) -> A:
        response = self._request(step, form.model_json_schema(), context)
        try:
            return form.model_validate(response.answer)
        except ValidationError as error:
            # 형식은 맞지만 계약의 규칙(미확인일 때만 이유를 적는 것 등)을 어겼다.
            raise _NoAnswer(f"{step}: {error}") from None

    def _request(
        self,
        step: str,
        output_schema: dict[str, JsonValue],
        context: list[JsonValue],
        tools: list[str] | None = None,
    ) -> LlmResponse:
        name = f"investigation.{step}"
        response = self._call(
            LlmRequest(
                task="investigation",
                prompt_name=name,
                prompt_version=read_prompt(name).version,
                context=context,
                output_schema=output_schema,
                tools=tools,
                run_id=self._run_id,
                step=step,
            )
        )
        if response.status != "ok":
            raise _NoAnswer(f"{step}: {response.status}")
        return response


def _not_judged(code: str, label: str, expected: str, spent: bool) -> Hypothesis:
    """AI가 상태를 정하지 못한 후보. spent는 조회 횟수를 다 썼는지다."""
    why = "조회 횟수를 다 써서" if spent else "조사가 일찍 멈춰"
    return Hypothesis(
        hypothesis_code=code,
        label=label,
        expected=expected,
        status="unverified",
        unverified_reason="query_limit" if spent else "stopped_early",
        evidence=Evidence(refs=[], note=f"{why} 확인하지 못했습니다."),
        counter_evidence=CounterEvidence(result="not_checked", refs=[], note=""),
        confirmed_issues=[],
    )


def _stop_reason(state: State) -> StopReason:
    unseen = any(each.unverified_reason == "query_limit" for each in state["hypotheses"])
    if _spent(state) and (unseen or not state["wants_stop"]):
        return "query_limit"
    unverified = any(each.status == "unverified" for each in state["hypotheses"])
    return "no_more_data" if unverified else "explained"


def _is_missing(result: ToolResult, day: date) -> bool:
    """하루 가운데 일부만 빠져도 그날은 빠진 날이다."""
    # 끝 시각은 빠진 구간에 들지 않는다. 하루가 모두 빠지면 끝이 다음 날 0시다.
    return any(
        gap.from_.date() <= day <= (gap.to - timedelta(microseconds=1)).date()
        for gap in result.gaps or []
    )


def _confidential(written: WrittenResult, state: State) -> list[str]:
    """문장과 후보가 근거로 붙인 대외비 기록의 번호. 후보의 글도 화면에 나온다."""
    refs = [ref for each in written.sentences for ref in each.refs]
    for each in state["hypotheses"]:
        refs += each.evidence.refs + each.counter_evidence.refs
        refs += [ref for issue in each.confirmed_issues for ref in issue.refs]
    cited = {(ref.query_no, ref.row_key) for ref in refs}
    return [
        row.row_key
        for each in state["queries"]
        for row in each.result.rows
        if (each.result.query_no, row.row_key) in cited
        and (row.values or {}).get("security_level") == "대외비"
    ]
