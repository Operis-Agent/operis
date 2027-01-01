"""코드로 하는 검사. 2번 근거와 5번 대외비. 설계는 docs/tools/answer-check.md 2, 3절."""

from operis.contracts.answer_check import (
    AnswerCheckRequest,
    Failure,
    FixAction,
    RecordedReason,
    Ref,
    Sentence,
)
from operis.contracts.document_search import can_read
from operis.contracts.investigation_request import InvestigationReceipt
from operis.contracts.tool_result import ResultRow, ToolResult

Queries = dict[int, ToolResult | InvestigationReceipt]

# 조회는 했는데 번호만 틀렸으면 다시 조회하지 않고 문장만 고치면 되므로 soften도 준다.
_EVIDENCE_ACTIONS: list[FixAction] = ["requery", "soften", "mark_unverified"]


def find_failures(request: AnswerCheckRequest) -> list[Failure]:
    """코드로 찾은 것만 돌려준다. 빈 목록이어도 통과가 아니다. 나머지 검사가 남아 있다."""
    # 볼 수 없는 문서가 섞인 답은 고치지 않으므로, 그 문서를 더 읽지 않게 여기서 멈춘다.
    if hidden := _hidden_document(request):
        return [
            Failure(sentence_index=None, check="confidential", reason=hidden, actions=[]),
        ]

    queries: Queries = {query.query_no: query for query in request.queries}
    failures: list[Failure] = []
    for index, sentence in enumerate(request.sentences):
        problem = _evidence_problem(sentence, queries, request.recorded_reasons or [])
        if problem:
            failures.append(
                Failure(
                    sentence_index=index,
                    check="no_evidence",
                    reason=problem,
                    actions=_EVIDENCE_ACTIONS,
                )
            )
    return failures


def _hidden_document(request: AnswerCheckRequest) -> str | None:
    for query in request.queries:
        if isinstance(query, InvestigationReceipt):
            continue
        for row in query.rows:
            level = (row.values or {}).get("security_level")
            doc_code = row.row_key.split("/")[0]
            if level is not None and not can_read(request.asker_role, doc_code, str(level)):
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
    if isinstance(query, ToolResult):
        if query.status != "ok":
            return f"{ref.query_no}번 조회는 상태가 {query.status}라 근거가 되지 않습니다."
        if ref.row_key is None and query.rows:
            return f"{ref.query_no}번 조회의 어느 줄이 근거인지 적지 않았습니다."
    if ref.row_key is None:
        return None
    row = _row(query, ref.row_key)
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

    cited = [(query, ref.row_key) for ref in sentence.refs if (query := queries.get(ref.query_no))]
    results = [query for query, _ in cited if isinstance(query, ToolResult)]
    rows = [row for query, row_key in cited if (row := _row(query, row_key))]
    # 저장된 조사의 후보 줄. 조회의 상태는 ok이므로 그 줄에 적힌 이유와 맞춰 본다.
    saved = [row.values for row in rows if row.values and "unverified_reason" in row.values]
    if saved:
        matched = any(values["unverified_reason"] == reason for values in saved)
    elif reason in ("query_limit", "stopped_early"):
        matched = reason in recorded_reasons
    elif reason == "low_count":
        matched = any(row.status == "low_count" for row in rows)
    elif reason == "missing":
        matched = any(result.gaps for result in results)  # missing인 조회에도 늘 적혀 있다.
    else:
        matched = any(result.status == reason for result in results)
    return None if matched else f"미확인인 이유({reason})가 조회한 기록과 맞지 않습니다."


def _row(query: ToolResult | InvestigationReceipt, row_key: str | None) -> ResultRow | None:
    if isinstance(query, InvestigationReceipt):
        return None
    return next((row for row in query.rows if row.row_key == row_key), None)
