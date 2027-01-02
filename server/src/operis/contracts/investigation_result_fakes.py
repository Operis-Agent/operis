"""계약 3의 가짜 결과. '자기잠식 의심'의 1.27 점검을 조사한 것이다.

조회 결과는 계약 1의 가짜 결과를 그대로 쓴다. 판정은 docs/investigation/flow.md 7절과 같고,
번호, 시각, 문장은 [예시]다. 줄어든 결제액 나누기와 과거 사례는 넣지 않아 실제 조사보다 짧다.
"""

from datetime import datetime, timedelta

from operis.contracts.investigation_result import (
    ConfirmedIssue,
    CounterEvidence,
    Evidence,
    Hypothesis,
    Investigation,
    InvestigationQuery,
    InvestigationResult,
    Ref,
    Sentence,
)
from operis.contracts.tool_result import KST, ToolResult
from operis.contracts.tool_result_fakes import (
    OTHER_PROMOTIONS_NONE,
    PRICE_CHANGES_NONE,
    PRODUCT_SALES_COMPARISON,
    PRODUCT_SALES_NON_PROMO,
    PRODUCT_VIEWS_HOME_BANNER,
    STOCK_NON_PROMO,
)

_STARTED_AT = datetime(2027, 1, 28, 7, 1, tzinfo=KST)
_NOT_CHECKED = CounterEvidence(result="not_checked", refs=[], note="")


def _query(seq_no: int, source: str, reason: str, result: ToolResult) -> InvestigationQuery:
    return InvestigationQuery(
        seq_no=seq_no,
        source=source,
        # product_count는 도구가 적는 값이라 AI가 넣는 조건에는 없다.
        params={
            key: value
            for key, value in result.conditions.items()
            if value is not None and key != "product_count"
        },
        period_from=datetime(2027, 1, 21, tzinfo=KST),
        period_to=datetime(2027, 1, 28, tzinfo=KST),
        selection_reason=reason,
        result=result.model_copy(update={"query_no": seq_no}),
        queried_at=_STARTED_AT + timedelta(seconds=10 * seq_no),
    )


QUERIES = [
    _query(1, "product_sales", "많이 줄어든 상품을 찾음", PRODUCT_SALES_NON_PROMO),
    _query(2, "product_sales", "비교 상품의 합계를 봄", PRODUCT_SALES_COMPARISON),
    _query(3, "product_views", "볼 기회가 A에서만 줄었는지 가른다.", PRODUCT_VIEWS_HOME_BANNER),
    _query(4, "stock", "품절이 있었는지 본다.", STOCK_NON_PROMO),
    _query(5, "price_changes", "가격이 바뀌었는지 본다.", PRICE_CHANGES_NONE),
    _query(6, "other_promotions", "겹친 행사가 있는지 본다.", OTHER_PROMOTIONS_NONE),
]


def _excluded(code: str, label: str, expected: str, refs: list[Ref], note: str) -> Hypothesis:
    return Hypothesis(
        hypothesis_code=code,
        label=label,
        expected=expected,
        status="excluded",
        unverified_reason=None,
        evidence=Evidence(refs=refs, note=note),
        counter_evidence=_NOT_CHECKED,
        confirmed_issues=[],
    )


_HOME_BANNER = Ref(query_no=3, row_key="home_banner")

EXPOSURE_DROP = Hypothesis(
    hypothesis_code="exposure_drop",
    label="볼 기회 감소",
    expected="A에서만 홈 배너 유입이 줄었을 것",
    status="kept",
    unverified_reason=None,
    evidence=Evidence(
        # 합친 줄과 줄어든 상품 줄을 모두 넣는다(flow.md 3절).
        refs=[
            Ref(query_no=3, row_key=row.row_key)
            for row in PRODUCT_VIEWS_HOME_BANNER.rows
            if row.verdict == "decreased"
        ],
        note="홈 배너 유입 A 0.021, B 0.213",
    ),
    counter_evidence=CounterEvidence(
        result="not_found",
        refs=[_HOME_BANNER],
        note="조회가 두 그룹에서 비슷하다는 결과는 없었다.",
    ),
    confirmed_issues=[],
)

RESULT = InvestigationResult(
    stop_reason="explained",
    hypotheses=[
        EXPOSURE_DROP,
        _excluded(
            "stockout",
            "품절",
            "비행사 상품이 품절됐을 것",
            [Ref(query_no=4, row_key=row.row_key) for row in STOCK_NON_PROMO.rows],
            "재고 기록이 있는 비행사 상품에는 품절이 없었다.",
        ),
        _excluded(
            "price_change",
            "가격 변경",
            "비행사 상품의 가격이 바뀌었을 것",
            [Ref(query_no=5, row_key=None)],
            "가격 변경이 없었다.",
        ),
        _excluded(
            "other_promo",
            "다른 행사",
            "비행사 상품이 다른 행사에 들었을 것",
            [Ref(query_no=6, row_key=None)],
            "겹친 행사가 없었다.",
        ),
    ],
    sentences=[
        Sentence(
            text="홈 배너로 들어온 1인당 상세 조회는 A 0.021회, B 0.213회입니다.",
            kind="observed",
            refs=[_HOME_BANNER],
            unverified_reason=None,
        ),
        Sentence(
            text="비교 니트를 볼 기회가 줄어든 것이 영향을 줬을 수 있습니다.",
            kind="inferred",
            refs=[_HOME_BANNER],
            unverified_reason=None,
        ),
        Sentence(
            text="1월 25일은 행동 기록이 일부 빠져 그날의 유입은 알 수 없습니다.",
            kind="unverified",
            refs=[_HOME_BANNER],
            unverified_reason="missing",
        ),
        Sentence(
            text="배너는 종료일까지 그대로 두고 지켜보세요.",
            kind="suggested_action",
            refs=[],
            unverified_reason=None,
        ),
        Sentence(
            text="내일 아침 점검에서 이어지는지 다시 확인합니다.",
            kind="suggested_action",
            refs=[],
            unverified_reason=None,
        ),
    ],
    suggested_action="keep_watching",
    open_questions=[
        "1.25 13:00~16:30의 유입을 모름",
        "고객이 구매를 바꾼 이유를 모름",
        "나머지 비행사 상품이 줄어든 이유를 모름",
    ],
    confidential_docs=[],
)

INVESTIGATION = Investigation(
    investigation_id=5,
    experiment_id=1,
    check_id=7,
    job_id=31,
    conversation_id=None,
    question_text=None,
    asked_by=None,
    prev_investigation_id=4,
    started_at=_STARTED_AT,
    finished_at=_STARTED_AT + timedelta(minutes=2),
    queries=QUERIES,
    result=RESULT,
)

# 두 그룹이 똑같이 겪어 후보는 제외하고 문제로만 적는다('잠깐 흔들림'의 1.26).
CONFIRMED_STOCKOUT = ConfirmedIssue(
    issue_type="stockout", product_code="PRD-00163", refs=[Ref(query_no=4, row_key="PRD-00163")]
)
