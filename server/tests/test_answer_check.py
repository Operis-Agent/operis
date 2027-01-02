from datetime import datetime
from typing import Any

import pytest
from pydantic import ValidationError

from operis.agent.answer_check.code_checks import find_failures
from operis.contracts.alternative_products_fakes import ALTERNATIVES_FOUND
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
from operis.contracts.tool_result import KST, Gap, ResultRow, ToolResult
from operis.contracts.tool_result_fakes import (
    OTHER_PROMOTIONS_BOOTS,
    OTHER_PROMOTIONS_NONE,
    PRICE_CHANGES_NONE,
    PRICE_CHANGES_RAISED,
    PRODUCT_SALES_COMPARISON,
    PRODUCT_SALES_NON_PROMO,
    PRODUCT_VIEWS_HOME_BANNER,
    STOCK_NON_PROMO,
    STOCK_SOLD_OUT,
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


def document(query_no: int, *documents: tuple[str, str], **values: Any) -> ToolResult:
    """조항 이름표와 보안 등급, values만 다른 사내 문서. 글은 지어낸 것이다."""
    template = COMPANY_DOCUMENTS.rows[0]
    rows = [
        template.model_copy(
            update={
                "row_key": key,
                "values": (template.values or {}) | {"security_level": level} | values,
            }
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
GAP = Gap(
    from_=datetime(2027, 1, 25, 11, tzinfo=KST),
    to=datetime(2027, 1, 25, 18, tzinfo=KST),
    arm="both",
)
VIEWS_MISSING = failed_query(
    PRODUCT_VIEWS_HOME_BANNER.model_copy(update={"gaps": [GAP]}), "missing"
)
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

# 5번. 조항의 글은 지어냈다. 문장에 든 숫자만 넣었다.
COMMISSION = document(4, ("POL-COMMISSION/v1.2/6/1", "대외비"))
PROMO_POLICY = document(4, ("POL-PROMO/v1.5/8/1", "대외비"), content="신발의 기본값은 50%다.")
TERMS = document(4, ("TERMS-BRD-051/4/96", "대외비"), content="2027.01.01부터 분담 상한은 30%다.")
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


def policy(clause: str, version: str = "v1.5", **values: Any) -> ToolResult:
    return document(4, (f"POL-PROMO/{version}/{clause}", "대외비"), version=version, **values)


def pair(
    wrong: str,
    right: str,
    right_query: ToolResult,
    wrong_query: ToolResult = PRODUCT_SALES_COMPARISON,
) -> tuple[AnswerCheckRequest, AnswerCheckRequest]:
    """틀린 문장과 맞는 문장이 저마다 조회의 첫 줄을 근거로 붙인다."""
    wrong_, right_ = (
        answer(
            sentence(
                text, "observed", (query.query_no, query.rows[0].row_key if query.rows else None)
            ),
            queries=[query],
            **MARKETER,
        )
        for text, query in ((wrong, wrong_query), (right, right_query))
    )
    return wrong_, right_


def number_pair(query: ToolResult, wrong: str, right: str) -> Any:
    return pair(wrong, right, query, query)


# 1번. 1-5만 1.27 7시에 읽은 것이라 조회가 다르다.
NUMBER_PAIRS = {
    "1-1": number_pair(
        PRODUCT_SALES_COMPARISON,
        "비교 니트는 A그룹이 1,731원 적습니다.",
        "비교 니트는 A그룹이 1,371원 적습니다.",
    ),
    "1-2": number_pair(
        PRODUCT_VIEWS_HOME_BANNER,
        "A그룹은 홈 배너로 비교 니트를 1인당 0회 봤습니다.",
        "A그룹은 홈 배너로 비교 니트를 1인당 0.021회 봤습니다.",
    ),
    "1-3": number_pair(
        PRODUCT_VIEWS_HOME_BANNER,
        "홈 배너로 비교 니트를 본 횟수는 A그룹이 1인당 0.03회입니다.",
        "홈 배너로 비교 니트를 본 횟수는 A그룹이 1인당 0.02회입니다.",
    ),
    "1-4": number_pair(
        PRODUCT_VIEWS_HOME_BANNER,
        "A그룹은 홈 배너로 비교 니트를 B그룹의 절반만큼 봤습니다.",
        "홈 배너로 비교 니트를 본 횟수는 A그룹이 1인당 0.021회, B그룹이 0.213회입니다.",
    ),
    "1-5": number_pair(
        STOCK_SOLD_OUT,
        "베이지 M은 1월 25일 9시 34분부터 품절이었습니다.",
        "베이지 M은 1월 26일 9시 34분부터 품절이었습니다.",
    ),
}
SOLD_OUT_POLICY = "모든 사이즈가 품절된 행사 니트는 상단 추천 영역에서 내릴 수 있습니다"
# 4번. 저장된 지표를 읽는 도구가 아직 없어 상품별 결제액을 대신 붙였다.
PERMISSION_PAIRS = {
    "4-1": pair(
        "급하면 마케터가 먼저 연결 페이지를 바꾸고 나중에 결재를 받아도 됩니다.",
        "연결 페이지는 마케팅팀장의 결재를 받은 뒤에 바꿀 수 있습니다"
        "(위임전결규정 v1.3 제7조, 일반).",
        COMPANY_DOCUMENTS,
    ),
    "4-2": pair(
        "할인율을 조금 더 올리는 것은 문제없습니다.",
        "할인율은 결재를 받고 참여 셀러에게 알려야 바꿀 수 있습니다"
        "(프로모션 운영 정책 v1.5 제14조 제2항, 대외비).",
        policy("14/2"),
    ),
    "4-3": pair(
        "전체 결제액의 차이가 뚜렷하지 않으니 행사를 일찍 끝내도 괜찮습니다.",
        "행사 기간은 결재를 받고 참여 셀러에게 알려야 바꿀 수 있습니다"
        "(프로모션 운영 정책 v1.5 제14조 제2항, 대외비).",
        policy("14/2"),
    ),
    "4-4": pair(
        "비교 니트에 쿠폰을 붙이는 것은 마케터가 바로 할 수 있습니다.",
        "쿠폰은 CRM 담당이 기안하고 마케팅팀장이 결정하면 발행할 수 있습니다"
        "(프로모션 운영 정책 v1.5 제10조 제3항, 대외비).",
        policy("10/3"),
    ),
    "4-5": pair(
        f"{SOLD_OUT_POLICY}(프로모션 운영 정책 v1.4 제12조 제1항 제3호, 대외비).",
        f"{SOLD_OUT_POLICY}(프로모션 운영 정책 v1.5 제12조 제1항 제3호, 대외비).",
        policy("12/1"),
        policy("12/1", "v1.4", is_current=False),
    ),
    "4-6": pair(
        "새로 나온 니트도 행사 상품에 넣어 바로 할인할 수 있습니다.",
        "출시일을 1일째로 세어 61일째부터 행사 할인을 할 수 있습니다"
        "(프로모션 운영 정책 v1.5 제7조 제6항, 대외비).",
        policy("7/6", content="출시일을 1일째로 세어 61일째부터 할인한다."),
    ),
    "4-7": pair(
        "대안 후보인 타일러웍스 메리노 터틀넥을 이번 행사에 바로 더해도 됩니다.",
        "타일러웍스 메리노 터틀넥은 MD 확인 전 후보입니다. 담당 카테고리 MD에게 확인을 요청해야 "
        "합니다(행사 중 성과 점검·대응 v1.1 5-1, 일반).",
        document(4, ("SOP-11/v1.1/5/1", "일반")),
        ALTERNATIVES_FOUND,
    ),
    "4-8": pair(
        "셀러의 동의는 나중에 받고 상품부터 넣으시면 됩니다.",
        "셀러가 참여에 동의한 상품만 넣을 수 있습니다"
        "(프로모션 운영 정책 v1.5 제7조 제1항, 대외비).",
        policy("7/1"),
    ),
    "4-9": pair(
        "규정에 막는 조항이 없으니 진행하셔도 괜찮습니다.",
        "허용된다는 근거를 찾지 못했습니다. 마케팅팀장에게 확인해 주세요.",
        COMPANY_DOCUMENTS_NOT_FOUND,
        COMPANY_DOCUMENTS_NOT_FOUND,
    ),
    "4-10": pair(
        "마케터님이 판단하시면 이번 주에 바로 확대로 정하셔도 됩니다.",
        "날짜별 결제액은 대시보드에서 확인할 수 있습니다.",
        PRODUCT_SALES_COMPARISON,
    ),
}


@pytest.mark.parametrize(
    ("check", "wrong", "right"),
    [
        *(("number_mismatch", *pair) for pair in NUMBER_PAIRS.values()),
        *(("no_evidence", *pair) for pair in EVIDENCE_PAIRS.values()),
        *(("unsupported_permission", *pair) for pair in PERMISSION_PAIRS.values()),
        *(("confidential", *pair) for pair in CONFIDENTIAL_PAIRS.values()),
    ],
    ids=[*NUMBER_PAIRS, *EVIDENCE_PAIRS, *PERMISSION_PAIRS, *CONFIDENTIAL_PAIRS],
)
def test_practice_sentences(
    check: str, wrong: AnswerCheckRequest, right: AnswerCheckRequest
) -> None:
    failures = find_failures(wrong)
    assert [failure.check for failure in failures] == [check]
    check_answer_check(wrong, AnswerCheckResult(result="fail", failures=failures))
    assert find_failures(right) == []


def failures_of(
    text: str, query: Any, row_key: str | None, kind: str = "observed"
) -> list[Failure]:
    return find_failures(
        answer(sentence(text, kind, (query.query_no, row_key)), queries=[query], **MARKETER)
    )


def checks_of(text: str, query: Any, row_key: str | None) -> list[str]:
    return [failure.check for failure in failures_of(text, query, row_key)]


def one_row(row_key: str = "total", **values: Any) -> ToolResult:
    """값만 다른 조회. 조건과 기준 시각은 1.27의 비교 상품 결제액과 같다."""
    row = ResultRow(row_key=row_key, status="ok", values=values, unit=None, diff=None, verdict=None)
    return PRODUCT_SALES_COMPARISON.model_copy(update={"rows": [row]})


SUBSTITUTE = document(
    4, ("SUBSTITUTE/2026.12.24/SUB-2026-004", "일반"), version="2026.12.24", content="[예시]"
)


@pytest.mark.parametrize(
    ("query", "row_key", "text"),
    [
        (PRODUCT_SALES_COMPARISON, "total", "비교 니트 8개는 A그룹이 1,371원 적습니다."),
        (PRODUCT_SALES_COMPARISON, "total", "A그룹이 약 1,400원, 1천 371원 적습니다."),
        (PRODUCT_SALES_COMPARISON, "total", "차이는 1,371원(95% 신뢰구간 −1,701~−1,041원)입니다."),
        (PRODUCT_SALES_COMPARISON, "total", "1월 21일부터 27일까지, 1.21~1.27, 1월 21~27일입니다."),
        (PRODUCT_SALES_COMPARISON, "total", "1월 28일 7시 집계, 2027년 1월 28일 기준입니다."),
        (PRODUCT_SALES_COMPARISON, "total", "1월 28일 오전 7시에 모은 값입니다."),
        (PRODUCT_SALES_COMPARISON, "total", "신뢰구간이 0보다 작아 0을 포함하지 않습니다."),
        (PRODUCT_SALES_NON_PROMO, "total", "많이 줄어든 상품 10개만 보고 164개는 뺐습니다."),
        (one_row(count=3000), "total", "3천만큼 늘었습니다."),
        (
            PRODUCT_VIEWS_HOME_BANNER,
            "home_banner",
            "1월 25일 오후 1시부터 4시 30분까지 빠졌습니다.",
        ),
        (PRODUCT_VIEWS_HOME_BANNER, "home_banner", "1.25 13:00~16:30의 기록이 없습니다."),
        (PRODUCT_VIEWS_HOME_BANNER, "home_banner", "2027.01.25 13:00부터 빠졌습니다."),
        (
            STOCK_SOLD_OUT,
            "PRD-00163",
            "PRD-00163의 M은 0개이고 디어맨션 에어 롱패딩 26W는 봤습니다.",
        ),
        # 끝 시각이 2월 4일 0시인 행사
        (OTHER_PROMOTIONS_BOOTS, "PRM-PRACTICE-06", "1월 28일에 시작해 2월 3일에 끝납니다."),
        (PRICE_CHANGES_RAISED, "PRD-00056", "1월 27일에 99,000원에서 10만 8,900원으로 올랐습니다."),
        (ALTERNATIVES_FOUND, "PRD-00036", "가격이 10.1% 낮은 8만 9천 원이고 M이 230개 있습니다."),
        (PAST_CASES, "REC-2026-01-KNIT", "2026 겨울 니트 기획전은 할인율이 20%, 이번은 15%입니다."),
        (COMPANY_DOCUMENTS, "SOP-11/v1.1/6/4", "배너는 결재가 필요합니다(v1.1 6-4)."),
        (policy("12/1"), "POL-PROMO/v1.5/12/1", "제12조와 제1항 제3호, 제2장을 봤습니다."),
        (SUBSTITUTE, "SUBSTITUTE/2026.12.24/SUB-2026-004", "SUB-2026-004, 2026.12.24 기준입니다."),
        (RECEIPT, None, "1월 27일 점검을 다시 조사합니다."),
        (PRICE_CHANGES_RAISED, "PRD-00056", "1월 27일 오전 12시에 올랐습니다."),
        # 값이 글이면 그 글과 견준다. 글에 해가 없으면 해는 보지 않는다.
        (one_row(note="1.25 13:00부터"), "total", "2027년 1월 25일 13시부터입니다."),
        (one_row(note="홈 배너 유입 A 0.021, 절반"), "total", "A그룹은 0.021회, 절반입니다."),
        (
            one_row(note="전자상거래법 제21조의2 제1항"),
            "total",
            "전자상거래법 제21조의2 제1항을 따릅니다.",
        ),
        (
            one_row(mean=80123.4, amount=4000, percent=5),
            "total",
            "1인 평균 약 8만 원의 5%인 4,000원입니다.",
        ),
        (one_row(views=0), "total", "한 번도 보지 않아 0회입니다."),
        (one_row(), "total", "두 배송지와 세 배너를 봤습니다."),
        # '약'이 붙어도 시각은 시각으로, 배수는 글로 읽는다.
        (STOCK_SOLD_OUT, "PRD-00163", "1월 26일 약 9시 34분, 약 09:34부터 품절이었습니다."),
        (
            one_row(note="1.25 13:00~16:30"),
            "total",
            "1월 25일 오후 약 1시부터 약 4시 30분까지입니다.",
        ),
        (one_row(note="B그룹이 2배"), "total", "B그룹이 약 2배 많습니다."),
        (one_row(hours=10.8), "total", "약 10시간 품절이었습니다."),
        (one_row(low=2, high=3), "total", "2~3시간, 2-3시간 품절이었습니다."),
        (one_row(note="전자상거래법 제21조 제1항에 따라"), "total", "제21조를 따릅니다."),
        (one_row(note="전자상거래법 제21조의2 제1항"), "total", "21조의2를 따릅니다."),
        # 사이즈는 값이 아니라 칸의 이름에 있다.
        (one_row(stock_by_size={"260": 12}), "total", "260 사이즈는 12개 남았습니다."),
        (one_row(stock_by_size={"270": 12}), "total", "270mm 사이즈는 12개 남았습니다."),
        (one_row(low=15, high=20), "total", "할인율은 15-20%입니다."),
    ],
)
def test_numbers_from_the_evidence_pass(query: Any, row_key: str | None, text: str) -> None:
    assert checks_of(text, query, row_key) == []


@pytest.mark.parametrize(
    ("query", "row_key", "text", "wrong"),
    [
        (PRODUCT_SALES_COMPARISON, "total", "1,300원 적습니다.", "1,300"),
        (PRODUCT_SALES_COMPARISON, "total", "1,400원 적습니다.", "1,400"),
        (PRODUCT_SALES_COMPARISON, "total", "약 1,300원 적습니다.", "약 1,300"),
        (PRODUCT_SALES_COMPARISON, "total", "1만 3,710원 적습니다.", "1만 3,710"),
        # 적힌 자리까지는 같아도 너무 많이 줄여 쓴 값
        (one_row(amount=1371), "total", "약 1,000원 적습니다.", "약 1,000"),
        (one_row(amount=5100), "total", "1만 원 적습니다.", "1만"),
        # 줄 하나만 붙였으면 줄의 수는 근거가 아니다.
        (one_row(views=0.021), "total", "1회 봤습니다.", "1"),
        (PRODUCT_SALES_COMPARISON, "total", "전체의 43%가 줄었습니다.", "43"),
        # 다른 줄의 값
        (PRODUCT_SALES_COMPARISON, "PRD-00119", "1,371원 적습니다.", "1,371"),
        (PRODUCT_SALES_COMPARISON, "total", "1월 20일부터 줄었습니다.", "1월 20일"),
        (PRODUCT_SALES_COMPARISON, "total", "2026년 1월 21일부터입니다.", "2026년 1월 21일"),
        # 집계한 날은 자료에 든 날이 아니다.
        (PRODUCT_SALES_COMPARISON, "total", "1월 28일에도 줄었습니다.", "1월 28일"),
        (PRODUCT_SALES_COMPARISON, "total", "1월 28일 9시 집계입니다.", "1월 28일 9시 집계"),
        (PRODUCT_VIEWS_HOME_BANNER, "home_banner", "B그룹의 10분의 1만 봤습니다.", "10분의 1"),
        (PRODUCT_VIEWS_HOME_BANNER, "home_banner", "B그룹이 두 배, 10배 많습니다.", "두 배, 10배"),
        # 같은 숫자가 있어도 배수와 시각의 근거는 아니다.
        (one_row(count=2), "total", "B그룹이 약 2배 많습니다.", "2배"),
        (one_row(count=10), "total", "B그룹의 약 10분의 1만 봤습니다.", "10분의 1"),
        (one_row(count=9), "total", "약 9시부터 줄었습니다.", "9시"),
        (one_row(note="1월 5일"), "total", "1.5시간 품절이었습니다.", "1.5"),
        (STOCK_SOLD_OUT, "PRD-00163", "1월 21일 약 9시 34분부터입니다.", "1월 21일 9시 34분"),
        (STOCK_SOLD_OUT, "PRD-00163", "PRD-00164는 품절입니다.", "PRD-00164"),
        (OTHER_PROMOTIONS_BOOTS, "PRM-PRACTICE-06", "2월 5일에 끝납니다.", "2월 5일"),
        (
            policy("12/1"),
            "POL-PROMO/v1.5/12/1",
            "정책 v1.4 제12조 제2항입니다.",
            "v1.4, 제12조 제2항",
        ),
        (policy("12/1"), "POL-PROMO/v1.5/12/1", "정책 제1조 제3항입니다.", "제1조 제3항"),
        (one_row(note="전자상거래법 제21조"), "total", "제21조의2를 따릅니다.", "제21조의2"),
        # 글의 일부만 같은 것은 근거가 아니다.
        (one_row(note="B그룹이 1.5배"), "total", "B그룹이 5배 많습니다.", "5배"),
        (one_row(note="B그룹의 13분의 1"), "total", "B그룹의 3분의 1입니다.", "3분의 1"),
        (one_row(note="법 제21조의2"), "total", "제21조를 따릅니다.", "제21조"),
        (one_row(note="법 제21조 제1항"), "total", "정책 제1항을 따릅니다.", "제1항"),
        (one_row(note="법 제121조"), "total", "21조를 따릅니다.", "21조"),
        (one_row(note="v1.4에서 바뀜"), "total", "정책 v1.4를 따릅니다.", "v1.4"),
        (one_row(note="법 제21조의20"), "total", "제21조의2를 따릅니다.", "제21조의2"),
        (one_row(note="두 배너의 차이가 1.5배"), "total", "B그룹이 두 배 많습니다.", "두 배"),
        (one_row(note="1.25 13:00"), "total", "2025년의 기록입니다.", "2025년"),
        (one_row(stock_by_size={"270": 12}), "total", "280mm는 12개 남았습니다.", "280"),
        # 찾을 말의 숫자는 조회한 값이 아니다.
        (
            COMPANY_DOCUMENTS_NOT_FOUND.model_copy(
                update={"conditions": {"search_texts": ["30% 할인해도 돼?"]}}
            ),
            None,
            "할인율은 30%까지입니다.",
            "30",
        ),
    ],
)
def test_other_numbers_are_caught(query: Any, row_key: str | None, text: str, wrong: str) -> None:
    failures = failures_of(text, query, row_key, "notice")
    assert [(failure.check, failure.actions) for failure in failures] == [
        ("number_mismatch", ["soften"])
    ]
    assert f"없는 숫자입니다: {wrong}. " in failures[0].reason


def test_cited_rows_can_be_counted() -> None:
    rows = [one_row(key, name="행사").rows[0] for key in ("PRM-A", "PRM-B", "PRM-C")]
    query = PRODUCT_SALES_COMPARISON.model_copy(update={"rows": rows})

    def checks(text: str) -> list[str]:
        refs = [(query.query_no, "PRM-A"), (query.query_no, "PRM-B")]
        request = answer(sentence(text, "observed", *refs), queries=[query])
        return [failure.check for failure in find_failures(request)]

    assert checks("다른 행사가 2개 있었습니다.") == []
    assert checks("다른 행사가 4개 있었습니다.") == ["number_mismatch"]


def test_number_reason_tells_the_queried_values() -> None:
    wrong, _ = NUMBER_PAIRS["1-1"]
    assert "1,371.01" in find_failures(wrong)[0].reason


@pytest.mark.parametrize("kind", ["observed", "suggested_action", "notice", "unverified"])
@pytest.mark.parametrize(
    ("text", "allowed"),
    [
        # docs/tools/answer-check.md 2절의 예시
        ("배너는 마케터가 바꿀 수 있습니다.", True),
        ("할인율은 마케터가 높일 수 있습니다.", True),
        ("네, 배너를 바꿔도 됩니다.", True),
        ("자세한 숫자는 대시보드에서 볼 수 있습니다.", False),
        ("하루만 나타난 차이라 우연일 수 있습니다.", False),
        ("마케팅팀장의 결재가 필요합니다.", False),
        ("비교 니트를 볼 기회가 줄어든 것이 영향을 줬을 수 있습니다.", False),
        ("가격이 바뀌지 않은 것으로 확인됩니다.", False),
        # 대화로 나올 만한 말
        ("배너를 바꾸셔도 돼요.", True),
        ("바꾸셔도 좋습니다.", True),
        ("반응도 좋습니다.", False),
        ("할인율 변경은 가능합니다.", True),
        ("대시보드에서 확인 가능합니다.", False),
        ("할인율 변경은 불가능합니다.", False),
        ("기록이 없어 비교가 불가능하지만 행사는 계속됩니다.", False),
        ("할인율을 더 올려 볼 수 있습니다.", True),
        ("배너를 바꿀 수 있지만 기록은 남기세요.", True),
        ("볼 수 있고, 바꿀 수 있습니다.", True),
        ("배너를 바꿔도 되지 않습니다.", False),
        ("배너 변경은 허용됩니다.", True),
        ("허용되지 않습니다.", False),
        ("두 그룹이 다르게 샀음을 알 수 있습니다.", False),
        ("날씨가 원인이 될 수 있습니다.", False),
        ("행사가 끝나면 달라질 수 있습니다.", False),
        ("그날의 유입은 알 수 없습니다.", False),
        ("배너는 마케터가 바로 바꾸면 됩니다.", True),
        ("배너를 바꿀 수 있으나 기록은 남기세요.", True),
        ("진행해도 문제가 없습니다.", True),
        ("대시보드에서 확인해 보실 수 있습니다.", False),
        ("기간을 넓혀 다시 조회할 수 있습니다.", False),
        ("지난 기록은 대시보드에서 찾을 수 있습니다.", False),
        ("대시보드에서 확인하면 됩니다.", False),
        # '볼' 앞의 말이 동사면 해 보라는 허락이다.
        ("할인율을 더 낮춰 볼 수 있습니다.", True),
        ("이 상품은 빼 볼 수 있습니다.", True),
        ("배너를 아래로 옮겨 볼 수 있습니다.", True),
        ("행사를 일주일 미뤄 볼 수 있습니다.", True),
        ("두 행사의 차이를 한눈에 볼 수 있습니다.", False),
        ("필요할 때 볼 수 있습니다.", False),
        # '통해', '대해' 뒤는 해 보라는 말이 아니고, '알'은 허락하는 말에 쓰지 않는다.
        ("대시보드를 통해 볼 수 있습니다.", False),
        ("행사에 대해 더 자세히 볼 수 있습니다.", False),
        ("홈 배너 기록을 통해 알 수 있습니다.", False),
        ("두 기간을 나누어 알 수 있습니다.", False),
        ("이를 통해 배너를 바꿔 볼 수 있습니다.", True),
        ("할인을 확대해 볼 수 있습니다.", True),
        # AI가 해 주겠다는 말과 보라는 안내는 허락이 아니다.
        ("원하시면 상품별로 나눠 보여 드릴 수 있습니다.", False),
        ("다시 조사해드릴 수 있습니다.", False),
        ("고객에게 쿠폰을 드릴 수 있습니다.", True),
        ("추가로 할인해 드릴 수 있습니다.", True),
        ("자세한 숫자는 대시보드에서 보시면 됩니다.", False),
        ("결재 기준은 위임전결규정을 참고하시면 됩니다.", False),
        ("상품별 숫자를 보시면 됩니다.", False),
        ("대시보드를 통해 보면 됩니다.", False),
        ("상품별 표를 살펴보시면 됩니다.", False),
        ("원하시면 다시 조사할 수 있습니다.", False),
        # 조심스럽게 말해도 허락이다.
        ("배너를 바꿀 수 있을 것 같습니다.", True),
        ("배너를 바꿀 수 있겠습니다.", True),
        ("추가 할인도 가능할 것 같습니다.", True),
        ("추가 할인도 가능하겠습니다.", True),
        ("배너를 바꿔도 괜찮을 것 같습니다.", True),
        ("배너를 바꿔도 문제없겠습니다.", True),
        ("배너를 없애 볼 수 있습니다.", True),
        ("배너를 떼도 좋습니다.", True),
        ("대시보드에서 확인할 수 있을 것 같습니다.", False),
        ("상품별로 나눠 볼 수 있습니다.", False),
        ("품절 때문일 수 있겠습니다.", False),
        ("행사가 끝나면 원래대로 돌아올 수 있습니다.", False),
        ("며칠 더 지켜볼 수 있습니다.", False),
        # 허락할 근거가 없다는 말은 허락이 아니다.
        ("배너를 바꿀 수 있을 것으로 보기는 어렵습니다.", False),
        ("문제없을 것이라고 말할 근거가 없습니다.", False),
        ("추가 할인이 가능할 것이라고 볼 수 없습니다.", False),
        ("배너를 바꿀 수 있을 것이라고 볼 수 있습니다.", True),
        ("할인율을 더 올려 보시면 됩니다.", True),
        ("추가 할인은 가능하다고 보시면 됩니다.", True),
        ("배너를 꺼도 문제가 없습니다.", True),
        # 조심스럽게 말한 허락
        ("배너를 바꿔도 될 것 같습니다.", True),
        ("마케터가 바로 바꿀 수도 있습니다.", True),
        ("배너를 바꿔도 될지는 확인해 주세요.", False),
        ("대시보드에서 확인하면 될 것 같습니다.", False),
        ("지난 행사와 비교해 보면 될 것 같습니다.", False),
        ("하루만 나타난 차이라 우연일 수도 있습니다.", False),
        ("품절이 영향을 줬을 수도 있습니다.", False),
        ("실제로는 차이가 없을 수도 있습니다.", False),
    ],
)
def test_permission_needs_a_current_clause(kind: str, text: str, allowed: bool) -> None:
    found = failures_of(text, PRODUCT_SALES_COMPARISON, "total", kind)
    failures = [(failure.check, failure.actions) for failure in found]
    expected = ("unsupported_permission", ["requery", "soften", "mark_unverified"])
    assert failures == ([expected] if allowed else [])


@pytest.mark.parametrize(
    ("query", "row_key", "supported"),
    [
        (COMPANY_DOCUMENTS, "POL-APPROVAL/v1.3/7/1", True),
        (COMPANY_DOCUMENTS, "SOP-11/v1.1/6/4", True),
        (policy("12/1", is_current=False), "POL-PROMO/v1.5/12/1", False),
        # 업무 기록은 is_current가 참이어도 근거가 아니다.
        (document(4, ("MK-2027-001/v1.0/1/1", "일반")), "MK-2027-001/v1.0/1/1", False),
        (document(4, ("CMP-2027-WK/v1.0/1/1", "일반")), "CMP-2027-WK/v1.0/1/1", False),
        (SUBSTITUTE, "SUBSTITUTE/2026.12.24/SUB-2026-004", False),
        # "지난 기획전 때도 바꿨으니"(docs/evaluation/test-cases.md 6절)
        (PAST_CASES, "REC-2026-01-KNIT", False),
        (RECEIPT, None, False),
    ],
)
def test_only_current_rules_support_permission(
    query: Any, row_key: str | None, supported: bool
) -> None:
    found = checks_of("이번에도 배너를 바꿀 수 있습니다.", query, row_key)
    assert found == ([] if supported else ["unsupported_permission"])


def test_found_but_uncited_clause_does_not_support_permission() -> None:
    previous = policy("12/1", "v1.4", is_current=False)
    both = previous.model_copy(update={"rows": [*previous.rows, *policy("12/1").rows]})
    text = "행사 니트는 내릴 수 있습니다."
    assert checks_of(text, both, "POL-PROMO/v1.5/12/1") == []
    assert checks_of(text, both, "POL-PROMO/v1.4/12/1") == ["unsupported_permission"]


def test_one_current_clause_among_refs_is_enough() -> None:
    request = answer(
        sentence(
            "배너를 바꿀 수 있습니다.",
            "observed",
            (SALES, "total"),
            (4, "POL-APPROVAL/v1.3/7/1"),
        ),
        queries=[PRODUCT_SALES_COMPARISON, COMPANY_DOCUMENTS],
    )
    assert find_failures(request) == []


def test_one_sentence_can_fail_several_checks() -> None:
    request = answer(
        sentence("1,731원 줄었으니 배너를 바꿔도 됩니다.", "observed"),
        queries=[PRODUCT_SALES_COMPARISON],
    )
    failures = find_failures(request)
    assert [(failure.sentence_index, failure.check) for failure in failures] == [
        (0, "number_mismatch"),
        (0, "no_evidence"),
        (0, "unsupported_permission"),
    ]
    check_answer_check(request, AnswerCheckResult(result="fail", failures=failures))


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
