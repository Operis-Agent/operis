"""계약 5의 가짜 결과. 1.27의 원인 조사가 사내 문서와 과거 사례를 찾았을 때다.

과거 사례의 값은 시연 DB(posong_demo_offset)의 experiment.promotion_records와 같다.
사내 문서의 content는 원본의 글이 아니라 기획서 5-4절의 요약이라 진짜 도구의 글과 다르다.
조회 번호는 계약 1의 가짜 결과(1~3)와 겹치지 않게 4부터 매겼다.
"""

from datetime import date, datetime

from operis.contracts.document_search import (
    ChangedCondition,
    CompanyDocument,
    DocumentConditions,
    MetricName,
    PastCase,
    PastCaseConditions,
    PastMetric,
    SharedCondition,
)
from operis.contracts.tool_result import KST, ResultRow, ToolResult

_AS_OF = datetime(2027, 1, 28, 7, tzinfo=KST)


def _result(
    query_no: int,
    source: str,
    conditions: DocumentConditions | PastCaseConditions,
    rows: dict[str, CompanyDocument | PastCase],
    next_action: str | None = None,
) -> ToolResult:
    return ToolResult(
        query_no=query_no,
        status="ok",
        rows=[
            ResultRow(
                row_key=row_key,
                status="ok",
                values=values.model_dump(mode="json"),
                unit=None,
                diff=None,
                verdict=None,
            )
            for row_key, values in rows.items()
        ],
        product_names=None,
        shared_by_both=None,
        conditions=conditions.model_dump(mode="json"),
        as_of=_AS_OF,
        sources=[source],
        gaps=None,
        next_action=next_action,
    )


def _documents(
    query_no: int,
    search_text: str,
    rows: dict[str, CompanyDocument | PastCase],
    next_action: str | None = None,
) -> ToolResult:
    conditions = DocumentConditions(
        search_texts=[search_text], include_previous=False, asker_role=None
    )
    return _result(query_no, "experiment.document_chunks", conditions, rows, next_action)


# 사내 문서, 찾음. 진짜 도구는 5개를 주고, 여기에는 꼭 찾아야 하는 두 조항만 넣었다.
COMPANY_DOCUMENTS = _documents(
    4,
    "지금 배너를 바꿔도 돼?",
    {
        "POL-APPROVAL/v1.3/7/1": CompanyDocument(
            doc_name="위임전결규정",
            clause="제7조",
            version="v1.3",
            effective_date=date(2027, 1, 4),
            is_current=True,
            security_level="일반",
            content="실험 중에 홈 배너를 바꾸려면 마케터가 기안하고 마케팅팀장의 결재를 받는다.",
        ),
        "SOP-11/v1.1/6/4": CompanyDocument(
            doc_name="행사 중 성과 점검·대응",
            clause="6-4",
            version="v1.1",
            effective_date=date(2027, 1, 4),
            is_current=True,
            security_level="일반",
            content=(
                "배너를 꼭 바꿔야 하면 마케터가 기안하고 마케팅팀장의 결재를 받는다. "
                "바꾼 시각과 이유를 기록하고, 그 뒤로는 점검과 알림을 멈춘다."
            ),
        ),
    },
)

# 사내 문서, 못 찾음. 볼 수 없는 문서만 있을 때도 똑같이 0건이다.
COMPANY_DOCUMENTS_NOT_FOUND = _documents(
    5,
    "판매 수수료율이 얼마야?",
    {},
    "찾을 말을 바꿔 한 번 더 찾을 수 있다. 그래도 없으면 근거를 찾지 못했다고 답한다. "
    "허용된다고 말하지 않는다(P-55).",
)


def _metric(name: MetricName, value: float, ci_low: float, ci_high: float) -> PastMetric:
    return PastMetric(
        name=name,
        value=value,
        ci_low=ci_low,
        ci_high=ci_high,
        comparable=False,
        reason="이번 행사가 진행 중이라 기간이 다르다.",
    )


# 과거 사례, 비슷한 기록이 먼저 나온다.
PAST_CASES = _result(
    6,
    "experiment.promotion_records",
    PastCaseConditions(experiment_id=1),
    {
        "REC-2026-01-KNIT": PastCase(
            record_code="REC-2026-01-KNIT",
            event_name="2026 겨울 니트 기획전",
            period_from=date(2026, 1, 15),
            period_to=date(2026, 1, 28),
            decision="hold",
            decision_reason=(
                "행사 니트는 뚜렷하게 늘었지만 전체 상품 결제액의 차이가 뚜렷하지 않았다"
                "(95% 신뢰구간이 0을 포함). 비행사 니트가 줄었는지는 고객별 유입 기록이 없어 "
                "확인하지 못했다."
            ),
            metrics=[
                _metric("promo", 1600, 900, 2300),
                _metric("non_promo", -900, -2300, 500),
                _metric("all", 700, -900, 2300),
            ],
            similarities=[
                SharedCondition(field="product_category", value="니트"),
                SharedCondition(field="season", value="겨울"),
            ],
            differences=[
                ChangedCondition(
                    field="slot_location", past="니트 카테고리 상단 배너", current="홈 첫 배너"
                ),
                ChangedCondition(field="discount_rate", past="20%", current="15%"),
            ],
            is_similar=True,
            security_level="대외비",
        ),
        "REC-2026-03-SNEAKERS": PastCase(
            record_code="REC-2026-03-SNEAKERS",
            event_name="2026 봄 스니커즈 기획전",
            period_from=date(2026, 3, 12),
            period_to=date(2026, 3, 25),
            decision="expand",
            decision_reason=(
                "전체 상품 결제액이 뚜렷하게 늘었고(95% 신뢰구간이 모두 0보다 큼) 미리 정한 "
                "최소 증가액 3,000원도 넘었다. 비행사 상품의 감소는 보이지 않았다."
            ),
            metrics=[
                _metric("promo", 3500, 2600, 4400),
                _metric("non_promo", 400, -1100, 1900),
                _metric("all", 3900, 2200, 5600),
            ],
            similarities=[SharedCondition(field="slot_location", value="홈 첫 배너")],
            differences=[
                ChangedCondition(field="product_category", past="신발(스니커즈)", current="니트"),
                ChangedCondition(field="discount_rate", past="10%", current="15%"),
                ChangedCondition(field="season", past="봄", current="겨울"),
            ],
            is_similar=False,
            security_level="대외비",
        ),
    },
)
