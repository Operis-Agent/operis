"""코드로 하는 검사. 1번 숫자, 2번 근거, 4번 근거 없이 허용, 5번 대외비.

설계는 docs/tools/answer-check.md 2, 3절. 숫자를 읽고 견주는 것은 number_check.py에 있다.
"""

import re

from operis.agent.answer_check.number_check import Queries, number_problem
from operis.contracts.answer_check import (
    AnswerCheckRequest,
    CheckName,
    Failure,
    FixAction,
    RecordedReason,
)
from operis.contracts.document_search import can_read
from operis.contracts.investigation_request import InvestigationReceipt
from operis.contracts.investigation_result import Ref, Sentence
from operis.contracts.tool_result import ResultRow, ToolResult

# 조회는 했는데 번호만 틀렸으면 다시 조회하지 않고 문장만 고치면 되므로 soften도 준다.
_EVIDENCE_ACTIONS: list[FixAction] = ["requery", "soften", "mark_unverified"]
_ACTIONS: dict[CheckName, list[FixAction]] = {
    "number_mismatch": ["soften"],  # 조회한 값을 reason에 알려 주므로 다시 조회하지 않는다
    "no_evidence": _EVIDENCE_ACTIONS,
    "unsupported_permission": _EVIDENCE_ACTIONS,
}

# '바꿔도', '낮춰 볼'처럼 뒤에 말이 이어지는 동사의 끝 글자.
# '와', '봐', '눠'는 넣지 않는다. '행사와 볼', '숫자를 봐도', '상품별로 나눠 볼'처럼 허락이 아닌
# 말이 많다.
_VERB_END = "해어아여려겨혀쳐켜셔꿔둬줘춰워뤄빼써꺼내애떼"
# '있을 것' 뒤에 '이라고 말할 근거가 없습니다'가 오면 허락이 아니다.
_GUESS = (
    r"것(?!(?:이라고|으로) (?:말|보|볼)(?:할|하기|기)?[는은]?\s?"
    r"(?:어렵|수[는가]? 없|근거[가는를]? (?:없|찾지|부족)))"
)
# 허용된다는 말. '됩니다'만 찾으면 '확인됩니다'까지 걸려 앞의 '도'와 '면'까지 본다.
_ALLOWING = re.compile(
    r"(?:도|면)\s?(?:됩니다|되(?:며|고|지만)|돼요|될 것)"
    rf"|[{_VERB_END}]도 (?:좋습니다|(?:문제|상관)[가이는은] 없습니다)"
    rf"|수도? 있(?:습니다|으며|으나|고|지만|으니|어요|을 {_GUESS}|겠)"
    rf"|(?<!불)가능(?:합니다|하며|하고|하지만|해요|할 {_GUESS}|하겠)"
    rf"|(?:괜찮|문제\s?없|상관\s?없)(?:습니다|으며|고|지만|[아어]요|을 {_GUESS}|겠)"
    r"|허용(?:됩니다|되며|되고)|무방합니다"
)
# 허락이 아닌 말. 볼 수 있다는 안내, 짐작, 저절로 일어나는 일이다. 연습하며 놓친 것을 보고 더한다.
# '일 수 있'을 통째로 넣으면 '할인율을 높일 수 있습니다'까지, '볼 수 있'을 통째로 넣으면 '올려 볼 수
# 있습니다'까지 빠진다.
_PAST = "".join(map(chr, range(ord("갔"), ord("힣") + 1, 28)))  # 받침이 ㅆ인 글자. 줬을, 샀을, 있을
_NOT_ALLOWING = re.compile(
    # '바꿔 볼'은 허락이지만 '통해 볼', '대해 볼'은 아니다.
    rf"(?:(?<![가-힣])(?:(?:(?<![{_VERB_END}] )|(?<=(?<![가-힣])[통대의]해 ))(?:볼|보실)|알|아실)"
    r"|살펴볼|지켜볼|채울"
    # AI가 해 주겠다는 말. '쿠폰을 드릴', '할인해 드릴'은 허락이라 '드릴'을 통째로 넣지 않는다.
    r"|(?:보여|알려|찾아|도와|(?:조사|확인|비교|조회|정리|설명)해)\s?드릴"
    r"|(?:확인|비교|조회|조사)(?:할|하실|해\s?볼|해\s?보실)|찾(?:을|으실)"
    rf"|[{_PAST}]을"
    r"|(?:우연|이유|때문|영향|원인|결과|효과|탓|것)일|(?:이유|원인|도움|참고)[이가] 될|영향을 줄"
    r"|다를|않을|보일|걸릴|끝날|나올|나타날|늘어날|줄어들|바뀔|돌아올|생길|미칠|남을|질"
    r"|필요할|어려울|많을|적을|없을) 수도? 있"
    # '가능하다고 보시면 됩니다'는 허락이라, 볼 것이나 볼 곳이 앞에 있을 때만 안내로 본다.
    r"|(?:(?:확인|비교|조회|참고)(?:하|해\s?보)|살펴\s?보"
    r"|(?:(?<=[을를] )|(?<=에서 )|(?<= 통해 ))보)"
    r"(?:시)?면\s?[됩되돼될]"
    r"|(?:확인|조회|비교)[이가은는도]?\s?가능|정도\s?[됩되돼]"
)
# 지난 행사의 품의서도 is_current가 참이라, 업무 기록은 지금 해도 된다는 근거가 되지 못한다.
_WORK_RECORDS = ("MK-", "CMP-", "SUBSTITUTE")


def find_failures(request: AnswerCheckRequest) -> list[Failure]:
    """코드로 찾은 것만 돌려준다. 빈 목록이어도 통과가 아니다. 나머지 검사가 남아 있다."""
    # 볼 수 없는 문서가 섞인 답은 고치지 않으므로, 그 문서를 더 읽지 않게 여기서 멈춘다.
    if hidden := _hidden_document(request):
        return [Failure(sentence_index=None, check="confidential", reason=hidden, actions=[])]

    queries: Queries = {query.query_no: query for query in request.queries}
    failures: list[Failure] = []
    for index, sentence in enumerate(request.sentences):
        problems: dict[CheckName, str | None] = {
            "number_mismatch": number_problem(sentence, queries),
            "no_evidence": _evidence_problem(sentence, queries, request.recorded_reasons or []),
            "unsupported_permission": _permission_problem(sentence, queries),
        }
        failures += [
            Failure(sentence_index=index, check=check, reason=problem, actions=_ACTIONS[check])
            for check, problem in problems.items()
            if problem
        ]
    return failures


def _hidden_document(request: AnswerCheckRequest) -> str | None:
    for query in request.queries:
        for row in _rows(query):
            if "security_level" not in (values := row.values or {}):
                continue
            # 등급이 비었으면 '일반'이 아니므로 can_read가 대외비로 본다.
            level, doc_code = str(values["security_level"]), row.row_key.split("/")[0]
            if not can_read(request.asker_role, doc_code, level):
                return f"{query.query_no}번 조회에 볼 수 없는 문서({doc_code})가 있습니다."
    return None


def _evidence_problem(
    sentence: Sentence, queries: Queries, recorded_reasons: list[RecordedReason]
) -> str | None:
    if sentence.kind == "unverified":
        return _reason_problem(sentence, queries, recorded_reasons)
    if sentence.kind not in ("observed", "inferred"):
        return None
    if not sentence.refs:
        return "붙인 근거가 없습니다."
    problems = [_ref_problem(ref, queries.get(ref.query_no)) for ref in sentence.refs]
    return " ".join(problem for problem in problems if problem) or None


def _ref_problem(ref: Ref, query: ToolResult | InvestigationReceipt | None) -> str | None:
    if query is None:
        return f"{ref.query_no}번 조회가 없습니다."
    if isinstance(query, ToolResult) and query.status != "ok":
        return f"{ref.query_no}번 조회는 상태가 {query.status}라 근거가 되지 않습니다."
    rows = _rows(query)
    if ref.row_key is None:
        return f"{ref.query_no}번 조회의 어느 줄이 근거인지 적지 않았습니다." if rows else None
    row = next((row for row in rows if row.row_key == ref.row_key), None)
    if row is None:
        return f"{ref.query_no}번 조회에 {ref.row_key} 줄이 없습니다."
    if row.status != "ok":
        return f"{ref.query_no}번 조회의 {ref.row_key} 줄은 {row.status}라 근거가 되지 않습니다."
    return None


def _reason_problem(
    sentence: Sentence, queries: Queries, recorded_reasons: list[RecordedReason]
) -> str | None:
    reason = sentence.unverified_reason
    if reason is None:
        return None  # 볼 수 있는 도구가 정말 없었는지는 검사 6의 ④가 본다.

    cited = [queries.get(ref.query_no) for ref in sentence.refs]
    results = [query for query in cited if isinstance(query, ToolResult)]
    rows = _cited_rows(sentence, queries)
    # 저장된 조사의 후보 줄에 적힌 이유. 그 조회의 상태는 ok라서 줄의 이유와 맞춰 본다.
    saved = [why for row in rows if (why := (row.values or {}).get("unverified_reason"))]
    if reason in saved:
        matched = True
    elif reason in ("query_limit", "stopped_early"):
        # 저장된 이유가 따로 있으면 이번 답의 횟수로 바꿔 말하지 못한다.
        matched = not saved and reason in recorded_reasons
    elif reason == "low_count":
        matched = any(row.status == "low_count" for row in rows)
    elif reason == "missing":
        matched = any(result.gaps for result in results)  # missing인 조회에도 늘 적혀 있다.
    else:
        matched = any(result.status == reason for result in results)
    return None if matched else f"미확인인 이유({reason})가 조회한 기록과 맞지 않습니다."


def _permission_problem(sentence: Sentence, queries: Queries) -> str | None:
    if not _ALLOWING.search(_NOT_ALLOWING.sub("", sentence.text)):
        return None
    for row in _cited_rows(sentence, queries):
        is_current = (row.values or {}).get("is_current") is True
        if is_current and not row.row_key.startswith(_WORK_RECORDS):
            return None
    return "허용된다고 말했지만 지금 시행 중인 조항이 붙어 있지 않습니다."


def _cited_rows(sentence: Sentence, queries: Queries) -> list[ResultRow]:
    return [
        row
        for ref in sentence.refs
        if (query := queries.get(ref.query_no))
        for row in _rows(query)
        if row.row_key == ref.row_key
    ]


def _rows(query: ToolResult | InvestigationReceipt) -> list[ResultRow]:
    return query.rows if isinstance(query, ToolResult) else []  # 접수 결과에는 줄이 없다.
