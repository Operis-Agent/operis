"""사내 문서. 근거가 될 조항을 찾는다. 카드는 docs/chat/document-search.md 5절이다."""

from collections.abc import Mapping
from datetime import datetime

import psycopg
from pydantic import JsonValue, ValidationError

from operis.contracts.document_search import AskerRole, DocumentConditions
from operis.contracts.tool_result import KST, ResultRow, ToolResult
from operis.data_access.documents.search import find_clauses
from operis.data_access.posong.connection import Scenario
from operis.data_access.tools._run import InvalidInput, run_query

_ALLOWED = ("search_texts", "include_previous")
_MAX_TEXTS = 3
# 찾을 말이 하나일 때와, 질문을 둘 이상으로 나눴을 때 읽는 조항의 수.
_ONE_TEXT, _SPLIT = 5, 10

_WRONG_INPUT = (
    "search_texts에 찾을 말을 1개에서 3개까지 빈 글 없이 넣고, include_previous에는 앞 판도 "
    "찾을지를 참이나 거짓으로 넣으세요. 다른 칸은 빼고 다시 조회하세요."
)
_NOT_FOUND = (
    "찾을 말을 바꿔 한 번 더 찾을 수 있다. 그래도 없으면 근거를 찾지 못했다고 답한다. "
    "허용된다고 말하지 않는다(P-55)."
)


def company_documents(
    scenario: Scenario,
    as_of: datetime | None,
    query_no: int,
    params: Mapping[str, JsonValue],
    *,
    asker_role: AskerRole | None,
    question: str | None,
) -> ToolResult:
    """params는 AI가 넣은 조건이고, 나머지는 코드가 넣는다. 실패해도 예외를 내지 않는다.

    question은 마케터가 물은 말 그대로다. 원인 조사에는 묻는 사람이 없어 직무와 함께 None이다.
    """
    given: dict[str, JsonValue] = {
        "search_texts": params.get("search_texts"),
        "include_previous": params.get("include_previous") or False,
        "asker_role": asker_role,
    }

    def read_conditions() -> DocumentConditions:
        try:
            conditions = DocumentConditions.model_validate(given)
        except ValidationError as error:
            raise InvalidInput(_WRONG_INPUT) from error
        texts = conditions.search_texts
        if (
            not 1 <= len(texts) <= _MAX_TEXTS
            or not all(text.strip() for text in texts)
            or not params.keys() <= set(_ALLOWED)
        ):
            raise InvalidInput(_WRONG_INPUT)
        return conditions

    def read(conn: psycopg.Connection, conditions: DocumentConditions) -> ToolResult:
        assert as_of is not None
        texts = conditions.search_texts
        is_split = len(texts) > 1
        clauses = find_clauses(
            conn,
            [*texts, question] if is_split and question else texts,
            day=as_of.astimezone(KST).date(),
            asker_role=asker_role,
            include_previous=conditions.include_previous,
            limit=_SPLIT if is_split else _ONE_TEXT,
        )
        return ToolResult(
            query_no=query_no,
            status="ok",
            rows=[
                ResultRow(
                    row_key=key,
                    status="ok",
                    values=document.model_dump(mode="json"),
                    unit=None,
                    diff=None,
                    verdict=None,
                )
                for key, document in clauses.items()
            ],
            product_names=None,
            shared_by_both=None,
            conditions=conditions.model_dump(mode="json"),
            as_of=as_of,
            sources=["experiment.document_chunks"],
            gaps=None,
            next_action=None if clauses else _NOT_FOUND,
        )

    return run_query(
        read_conditions,
        read,
        scenario=scenario,
        as_of=as_of,
        query_no=query_no,
        failed_conditions=given,
    )
