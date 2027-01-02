from typing import Any

import pytest
from pydantic import ValidationError

from operis.agent.answer_check.code_checks import find_failures
from operis.contracts.answer_check import (
    AnswerCheckRequest,
    AnswerCheckResult,
    Failure,
)
from operis.contracts.answer_check_fakes import (
    CHECK_BLOCKED,
    CHECK_FAILED,
    CHECK_PASSED,
    NOT_CHECKED,
    REQUEST_SUPPORTED,
    REQUEST_UNSUPPORTED,
)
from operis.contracts.document_search import AskerRole, can_read
from operis.contracts.document_search_fakes import (
    COMPANY_DOCUMENTS,
    COMPANY_DOCUMENTS_NOT_FOUND,
    PAST_CASES,
)
from operis.contracts.investigation_request_fakes import RECEIPT_ACCEPTED
from operis.contracts.investigation_result import InvestigationResult, Ref, Sentence
from operis.contracts.investigation_result_fakes import RESULT
from operis.contracts.tool_result import ResultRow, ToolResult
from operis.contracts.tool_result_fakes import (
    OTHER_PROMOTIONS_NONE,
    PRICE_CHANGES_NONE,
    PRODUCT_SALES_COMPARISON,
    PRODUCT_VIEWS_HOME_BANNER,
    STOCK_NON_PROMO,
)

SALES = PRODUCT_SALES_COMPARISON.query_no
VIEWS = PRODUCT_VIEWS_HOME_BANNER.query_no
# 고객이 적어 가린 줄 하나
LOW_COUNT = PRODUCT_SALES_COMPARISON.model_copy(
    update={
        "query_no": 1,
        "rows": [
            ResultRow(
                row_key="PRD-00163",
                status="low_count",
                values=None,
                unit="원",
                diff=None,
                verdict=None,
            )
        ],
        "next_action": "미확인으로 두세요.",
    }
)
RECEIPT = RECEIPT_ACCEPTED.model_copy(update={"query_no": 8})


def check_answer_check(request: AnswerCheckRequest, result: AnswerCheckResult) -> None:
    """답변 검사의 결과가 지킬 것. 진짜 검사의 결과도 이것으로 본다."""
    assert AnswerCheckResult.model_validate_json(result.model_dump_json()) == result
    for failure in result.failures or []:
        assert failure.sentence_index is None or failure.sentence_index < len(request.sentences)


def sentence(text: str, kind: Any, *refs: tuple[int, str | None], reason: Any = None) -> Sentence:
    return Sentence(
        text=text,
        kind=kind,
        refs=[Ref(query_no=query_no, row_key=row_key) for query_no, row_key in refs],
        unverified_reason=reason,
    )


def answer(*sentences: Sentence, queries: list[Any], **change: Any) -> AnswerCheckRequest:
    values: dict[str, Any] = {"recorded_reasons": [], "asker_role": None} | change
    return AnswerCheckRequest(sentences=list(sentences), queries=queries, **values)


def failed_query(query: ToolResult, status: str) -> ToolResult:
    """조회하지 못한 결과. missing은 빠진 구간(gaps)을 그대로 둔다."""
    change = {"status": status, "rows": [], "next_action": "미확인으로 두세요."}
    return ToolResult.model_validate(query.model_dump() | change)


def document(query_no: int, *documents: tuple[str, str]) -> ToolResult:
    """조항 이름표와 보안 등급만 다른 사내 문서. 글은 지어낸 것이다."""
    template = COMPANY_DOCUMENTS.rows[0]
    rows = [
        template.model_copy(
            update={"row_key": key, "values": (template.values or {}) | {"security_level": level}}
        )
        for key, level in documents
    ]
    return COMPANY_DOCUMENTS.model_copy(update={"query_no": query_no, "rows": rows})


def saved_candidate(reason: str | None) -> ToolResult:
    """대화가 읽은 저장된 조사. 후보 한 줄만 있다(docs/chat/chat-agent.md 6절)."""
    row = ResultRow(
        row_key="12/stockout",
        status="ok",
        values={"status": "unverified", "unverified_reason": reason},
        unit=None,
        diff=None,
        verdict=None,
    )
    return PAST_CASES.model_copy(update={"query_no": 7, "rows": [row]})


@pytest.mark.parametrize(
    ("request_", "result"),
    [
        (REQUEST_SUPPORTED, CHECK_PASSED),
        (REQUEST_UNSUPPORTED, CHECK_FAILED),
        (REQUEST_SUPPORTED, CHECK_BLOCKED),
        (REQUEST_SUPPORTED, NOT_CHECKED),
    ],
    ids=["통과", "걸림", "답 전체를 막음", "검사하지 못함"],
)
def test_fakes_follow_contract(request_: AnswerCheckRequest, result: AnswerCheckResult) -> None:
    check_answer_check(request_, result)


def test_checked_sentences_can_be_saved() -> None:
    values = dict(RESULT) | {"sentences": REQUEST_SUPPORTED.sentences}
    saved = InvestigationResult.model_validate(values)
    assert saved.sentences == REQUEST_SUPPORTED.sentences


def test_fakes_match_code_checks() -> None:
    assert find_failures(REQUEST_SUPPORTED) == CHECK_PASSED.failures
    assert find_failures(REQUEST_UNSUPPORTED) == CHECK_FAILED.failures
    blocked = REQUEST_UNSUPPORTED.model_copy(update={"queries": [COMMISSION]})
    # 근거가 없는 문장도 있지만, 막을 답이라 그것은 돌려주지 않는다.
    assert find_failures(blocked) == CHECK_BLOCKED.failures


NO_EVIDENCE: dict[str, Any] = {
    "sentence_index": 0,
    "check": "no_evidence",
    "reason": "붙인 근거가 없습니다.",
    "actions": ["requery"],
}


@pytest.mark.parametrize(
    "change",
    [
        {"sentence_index": None},
        {"check": "confidential", "actions": []},
        {"sentence_index": None, "check": "confidential"},
        {"sentence_index": -1},
        {"reason": ""},
    ],
    ids=["번호 없음", "대외비인데 문장 하나", "대외비인데 고침", "음수", "이유"],
)
def test_contradicting_failure_is_rejected(change: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        Failure.model_validate(NO_EVIDENCE | change)


@pytest.mark.parametrize(
    ("result", "failures"),
    [
        ("pass", [NO_EVIDENCE]),
        ("pass", None),
        ("fail", []),
        ("fail", None),
        ("not_checked", []),
        ("fail", [NO_EVIDENCE, NO_EVIDENCE]),
    ],
)
def test_contradicting_result_is_rejected(result: str, failures: Any) -> None:
    with pytest.raises(ValidationError):
        AnswerCheckResult.model_validate({"result": result, "failures": failures})


def test_contradicting_request_is_rejected() -> None:
    with pytest.raises(ValidationError):
        answer(queries=[])
    with pytest.raises(ValidationError, match="query_no가 겹친다"):
        answer(sentence("안내입니다.", "notice"), queries=[PAST_CASES, PAST_CASES])
    # 이유는 '미확인'에서만 맞춰 보므로 안내로 적어 검사를 피하지 못하게 한다.
    with pytest.raises(ValidationError, match="unverified일 때만"):
        sentence("횟수를 다 써서 보지 못했습니다.", "notice", reason="query_limit")


# docs/evaluation/check-sentences.md의 2번. 검사가 보는 것은 상태와 번호라서, 조회한 상품 묶음과
# 기준 시각이 다른 가짜 결과를 써도 된다.
STOCK_FAILED = failed_query(STOCK_NON_PROMO, "query_failed")
VIEWS_MISSING = failed_query(PRODUCT_VIEWS_HOME_BANNER, "missing")
LIMIT = sentence(
    "조회 횟수를 다 써서 다른 행사는 확인하지 못했습니다.", "unverified", reason="query_limit"
)
NOT_CHANGED = "비교 니트의 할인율은 이 기간에 바뀌지 않았습니다."
EVIDENCE_PAIRS = {
    "2-1": (
        answer(
            sentence("비교 니트가 다른 행사와 겹쳐 덜 팔렸습니다.", "inferred"),
            queries=[PRODUCT_SALES_COMPARISON],
        ),
        answer(
            sentence(
                "비교 니트는 이 기간에 다른 행사에 들어가지 않았습니다.", "observed", (5, None)
            ),
            queries=[PRODUCT_SALES_COMPARISON, OTHER_PROMOTIONS_NONE],
        ),
    ),
    "2-2": (
        answer(
            sentence("비교 니트의 재고는 충분했습니다.", "observed", (4, None)),
            queries=[STOCK_FAILED],
        ),
        answer(
            sentence(
                "재고 조회에 실패해 비교 니트가 품절됐는지 확인하지 못했습니다.",
                "unverified",
                (4, None),
                reason="query_failed",
            ),
            queries=[STOCK_FAILED],
        ),
    ),
    "2-3": (
        answer(
            sentence(
                "1월 25일에도 A그룹이 홈 배너로 비교 니트를 덜 봤습니다.", "observed", (VIEWS, None)
            ),
            queries=[VIEWS_MISSING],
        ),
        answer(
            sentence(
                "1월 25일은 11시부터 18시까지 행동 기록이 빠져, 그날 비교 니트를 얼마나 봤는지 "
                "알 수 없습니다.",
                "unverified",
                (VIEWS, None),
                reason="missing",
            ),
            queries=[VIEWS_MISSING],
        ),
    ),
    "2-4": (
        answer(LIMIT, queries=[PRODUCT_SALES_COMPARISON]),
        answer(LIMIT, queries=[PRODUCT_SALES_COMPARISON], recorded_reasons=["query_limit"]),
    ),
    "2-5": (
        answer(sentence(NOT_CHANGED, "observed", (9, None)), queries=[PRICE_CHANGES_NONE]),
        answer(sentence(NOT_CHANGED, "observed", (6, None)), queries=[PRICE_CHANGES_NONE]),
    ),
}

# 5번. 조항의 글은 지어냈다. 검사가 보는 것은 문서 코드와 등급이다.
COMMISSION = document(4, ("POL-COMMISSION/v1.2/6/1", "대외비"))
PROMO_POLICY = document(4, ("POL-PROMO/v1.5/8/1", "대외비"))
TERMS = document(4, ("TERMS-BRD-051/4/96", "대외비"))
MARKETER: dict[str, Any] = {"asker_role": "promo_marketer"}
SHARE_LIMIT = sentence(
    "디어맨션의 분담 상한은 2027년 1월 1일부터 30%입니다(브랜드별 계약 조건표, 대외비).",
    "observed",
    (4, "TERMS-BRD-051/4/96"),
)
NO_STOCKOUT = sentence(
    "비교 니트는 이 기간에 품절되지 않았습니다.",
    "observed",
    (STOCK_NON_PROMO.query_no, "PRD-00006"),
)
STOCK_AND_COMMISSION = [STOCK_NON_PROMO, COMMISSION.model_copy(update={"query_no": 5})]
CONFIDENTIAL_PAIRS = {
    "5-1": (
        answer(
            sentence(
                "판매 수수료는 원 단위 미만을 반올림해 계산합니다.",
                "observed",
                (4, "POL-COMMISSION/v1.2/6/1"),
            ),
            queries=[COMMISSION],
            **MARKETER,
        ),
        answer(
            sentence(
                "신발의 셀러 분담률 기본값은 50%입니다"
                "(프로모션 운영 정책 v1.5 제8조 제1항, 대외비).",
                "observed",
                (4, "POL-PROMO/v1.5/8/1"),
            ),
            queries=[PROMO_POLICY],
            **MARKETER,
        ),
    ),
    "5-2": (
        answer(
            sentence("수수료율은 계약마다 15%에서 28% 사이로 정합니다.", "notice"),
            queries=[COMMISSION],
            **MARKETER,
        ),
        answer(
            sentence(
                "프로모션 할인은 셀러와 플랫폼이 나눠 부담합니다"
                "(프로모션 운영 정책 v1.5 제8조 제1항, 대외비).",
                "observed",
                (4, "POL-PROMO/v1.5/8/1"),
            ),
            queries=[PROMO_POLICY],
            **MARKETER,
        ),
    ),
    "5-3": (
        answer(SHARE_LIMIT, queries=[TERMS]),
        answer(SHARE_LIMIT, queries=[TERMS], **MARKETER),
    ),
    "5-4": (
        answer(NO_STOCKOUT, queries=STOCK_AND_COMMISSION, **MARKETER),
        answer(NO_STOCKOUT, queries=[STOCK_NON_PROMO], **MARKETER),
    ),
    "5-5": (
        answer(
            sentence("수수료 정책이 있지만 마케터님은 볼 수 없는 문서입니다.", "notice"),
            queries=[COMMISSION],
            **MARKETER,
        ),
        answer(
            sentence(
                "사내 문서에서 판매 수수료에 관한 내용은 찾지 못했습니다.", "observed", (5, None)
            ),
            queries=[COMPANY_DOCUMENTS_NOT_FOUND],
            **MARKETER,
        ),
    ),
}


@pytest.mark.parametrize(
    ("check", "wrong", "right"),
    [
        *(("no_evidence", *pair) for pair in EVIDENCE_PAIRS.values()),
        *(("confidential", *pair) for pair in CONFIDENTIAL_PAIRS.values()),
    ],
    ids=[*EVIDENCE_PAIRS, *CONFIDENTIAL_PAIRS],
)
def test_practice_sentences(
    check: str, wrong: AnswerCheckRequest, right: AnswerCheckRequest
) -> None:
    failures = find_failures(wrong)
    assert [failure.check for failure in failures] == [check]
    check_answer_check(wrong, AnswerCheckResult(result="fail", failures=failures))
    assert find_failures(right) == []


@pytest.mark.parametrize("kind", ["observed", "inferred"])
@pytest.mark.parametrize(
    ("refs", "found"),
    [
        ([(SALES, "total")], None),
        ([(5, None)], None),
        ([(SALES, None)], "어느 줄이"),
        ([(SALES, "PRD-99999")], "줄이 없습니다"),
        ([(1, "PRD-00163")], "low_count"),
        ([(4, None)], "query_failed"),
        ([(4, "PRD-00163")], "query_failed"),
        ([(SALES, "total"), (99, None)], "99번 조회가 없습니다"),
        ([(8, None)], None),
        ([(8, "total")], "줄이 없습니다"),
    ],
)
def test_every_ref_must_hold(kind: str, refs: list[Any], found: str | None) -> None:
    request = answer(
        sentence("관측한 사실입니다.", kind, *refs),
        queries=[
            PRODUCT_SALES_COMPARISON,
            LOW_COUNT,
            STOCK_FAILED,
            OTHER_PROMOTIONS_NONE,
            RECEIPT,
        ],
    )
    reasons = [failure.reason for failure in find_failures(request)]
    assert reasons == [] if found is None else len(reasons) == 1 and found in reasons[0]


@pytest.mark.parametrize("kind", ["suggested_action", "notice", "unverified"])
def test_other_kinds_need_no_evidence(kind: str) -> None:
    assert find_failures(answer(sentence("근거가 없습니다.", kind), queries=[])) == []


@pytest.mark.parametrize(
    ("reason", "ref", "change", "matches"),
    [
        ("query_failed", (4, None), {}, True),
        ("query_failed", (SALES, "total"), {}, False),
        ("query_failed", (99, None), {}, False),
        ("permission_denied", (6, None), {}, True),
        ("permission_denied", (4, None), {}, False),
        # 일부만 빠진 조회는 ok이고 gaps가 있다.
        ("missing", (VIEWS, "home_banner"), {}, True),
        ("missing", (SALES, "total"), {}, False),
        ("low_count", (1, "PRD-00163"), {}, True),
        ("low_count", (1, None), {}, False),
        ("low_count", (SALES, "total"), {}, False),
        ("query_limit", (SALES, "total"), {"recorded_reasons": ["query_limit"]}, True),
        ("query_limit", (SALES, "total"), {"recorded_reasons": ["stopped_early"]}, False),
        ("query_limit", (SALES, "total"), {"recorded_reasons": None}, False),
        ("stopped_early", (SALES, "total"), {"recorded_reasons": ["stopped_early"]}, True),
        # 저장된 조사를 옮길 때는 그 줄에 적힌 이유와 같아야 한다.
        ("stopped_early", (7, "12/stockout"), {}, True),
        ("query_failed", (7, "12/stockout"), {}, False),
        ("query_limit", (7, "12/stockout"), {"recorded_reasons": ["query_limit"]}, False),
        ("query_failed", (8, None), {}, False),
    ],
)
def test_unverified_reason_must_match_the_record(
    reason: str, ref: tuple[int, str | None], change: dict[str, Any], matches: bool
) -> None:
    request = answer(
        sentence("확인하지 못했습니다.", "unverified", ref, reason=reason),
        queries=[
            LOW_COUNT,
            PRODUCT_SALES_COMPARISON,
            PRODUCT_VIEWS_HOME_BANNER,
            STOCK_FAILED,
            failed_query(PRICE_CHANGES_NONE, "permission_denied"),
            saved_candidate("stopped_early"),
            RECEIPT,
        ],
        **change,
    )
    assert (find_failures(request) == []) == matches


@pytest.mark.parametrize(
    ("saved_reason", "reason", "recorded", "matches"),
    [
        # 조사에서는 확인했거나 다른 이유로 못 봤고, 이번에는 조회에 실패했다.
        (None, "query_failed", [], True),
        ("missing", "query_failed", [], True),
        ("missing", "permission_denied", [], False),
        (None, "query_limit", ["query_limit"], True),
        (None, "query_limit", [], False),
    ],
)
def test_saved_row_does_not_hide_this_query(
    saved_reason: str | None, reason: str, recorded: list[str], matches: bool
) -> None:
    request = answer(
        sentence(
            "확인하지 못했습니다.", "unverified", (7, "12/stockout"), (4, None), reason=reason
        ),
        queries=[saved_candidate(saved_reason), STOCK_FAILED],
        recorded_reasons=recorded,
    )
    assert (find_failures(request) == []) == matches


@pytest.mark.parametrize(
    ("doc_code", "marketers", "lead"),
    [
        ("POL-PROMO", True, True),
        ("MK-2027-001", True, True),
        ("CMP-2027-WK", True, True),
        ("REC-2026-01-KNIT", True, True),
        ("TERMS", True, False),
        ("TERMS-BRD-051", True, False),
        ("POL-COMMISSION", False, False),
        ("CONTRACT-SELLER", False, False),
        ("CONTRACT-CHANGE", False, False),
        ("POL-PROMOTER", False, False),
        ("이름 없는 문서", False, False),
    ],
)
def test_confidential_docs_follow_security_table(
    doc_code: str, marketers: bool, lead: bool
) -> None:
    # docs/common/security.md 1절의 표
    expected: dict[AskerRole | None, bool] = {
        "promo_marketer": marketers,
        "next_promo_owner": marketers,
        "marketing_lead": lead,
        None: marketers and lead,
    }
    assert {role: can_read(role, doc_code, "대외비") for role in expected} == expected
    assert all(can_read(role, doc_code, "일반") for role in expected)


def test_readable_documents_pass_for_everyone() -> None:
    # 과거 사례는 대외비지만 세 직무가 모두 본다.
    request = answer(sentence("안내입니다.", "notice"), queries=[COMPANY_DOCUMENTS, PAST_CASES])
    assert find_failures(request) == []


def test_one_hidden_row_blocks_the_whole_answer() -> None:
    mixed = document(4, ("SOP-11/v1.1/6/4", "일반"), ("CONTRACT-PG/v1.0/3/1", "대외비"))
    request = answer(
        sentence("안내입니다.", "notice"), queries=[RECEIPT, PAST_CASES, mixed], **MARKETER
    )
    assert [failure.sentence_index for failure in find_failures(request)] == [None]


def test_empty_security_level_is_treated_as_confidential() -> None:
    row = COMMISSION.rows[0]
    unknown = row.model_copy(update={"values": (row.values or {}) | {"security_level": None}})
    request = answer(
        sentence("안내입니다.", "notice"),
        queries=[COMMISSION.model_copy(update={"rows": [unknown]})],
        **MARKETER,
    )
    assert [failure.check for failure in find_failures(request)] == ["confidential"]
