"""계약 1의 가짜 결과. 1.27의 원인 조사가 부르는 조회 세 개다.

값은 시연 DB(posong_demo_offset)의 1.21~1.27을 기준 시각 1.28 7시로 계산한 것이라 진짜 도구도
같은 값을 내야 한다. 조회 번호는 model_copy(update={"query_no": 4})로 바꿔 쓴다.
"""

from datetime import date, datetime

from operis.contracts.tool_result import (
    KST,
    Diff,
    Gap,
    ProductConditions,
    ResultRow,
    ToolResult,
    Verdict,
)

_AS_OF = datetime(2027, 1, 28, 7, tzinfo=KST)
_FROM, _TO = date(2027, 1, 21), date(2027, 1, 27)
_OMITTED = "상품 164개를 생략했습니다. 많이 줄어든 상품부터 10개만 적었습니다."
_LOW_COUNT = " 생략한 상품 가운데 102개는 고객이 적어 순서에 넣지 않았습니다."

_NAMES = {
    "PRD-00001": "디어맨션 헤비 구스 롱패딩",
    "PRD-00002": "노던레인 덕다운 롱패딩",
    "PRD-00004": "그레이독 캐시미어 블렌드 코트",
    "PRD-00012": "오크앤로우 다운 롱패딩",
    "PRD-00036": "타일러웍스 메리노 터틀넥 니트",
    "PRD-00048": "시에나로 케이블 풀오버 니트",
    "PRD-00056": "레이어드온 케이블 풀오버 니트",
    "PRD-00092": "루프탄 캐시미어 블렌드 가디건",
    "PRD-00097": "헨더필드 메리노 터틀넥 니트",
    "PRD-00119": "플로앤 케이블 풀오버 니트",
    "PRD-00124": "누벨리에 케이블 풀오버 니트",
    "PRD-00163": "디어맨션 메리노 터틀넥 니트",
}


def _row(
    unit: str,
    row_key: str,
    a: float,
    b: float,
    diff: float,
    ci_low: float | None,
    ci_high: float | None,
    verdict: Verdict | None,
) -> ResultRow:
    return ResultRow(
        row_key=row_key,
        status="ok",
        values={"per_customer_a": a, "per_customer_b": b},
        unit=unit,
        diff=Diff(value=diff, ci_low=ci_low, ci_high=ci_high),
        verdict=verdict,
    )


def _names(rows: list[ResultRow]) -> dict[str, str]:
    return {row.row_key: _NAMES[row.row_key] for row in rows if row.row_key in _NAMES}


def _sales(query_no: int, conditions: ProductConditions, rows: list[ResultRow]) -> ToolResult:
    return ToolResult(
        query_no=query_no,
        status="ok",
        rows=rows,
        product_names=_names(rows),
        shared_by_both=False,
        conditions=conditions.model_dump(mode="json"),
        as_of=_AS_OF,
        sources=["experiment.assigned_order_items", "experiment.assignments"],
        gaps=[],
        next_action=_OMITTED + _LOW_COUNT if conditions.product_group == "non_promo" else None,
    )


# 상품별 결제액, 비행사 상품
PRODUCT_SALES_NON_PROMO = _sales(
    1,
    ProductConditions(
        product_group="non_promo", period_from=_FROM, period_to=_TO, product_count=174
    ),
    [
        _row("원", "total", 10407.82, 12713.38, -2305.56, -3287.03, -1324.09, "decreased"),
        _row("원", "PRD-00001", 1420.38, 1831.16, -410.78, -850.34, 28.77, "no_clear_diff"),
        _row("원", "PRD-00119", 238.74, 499.12, -260.38, -388.47, -132.29, "decreased"),
        _row("원", "PRD-00048", 267.00, 500.56, -233.56, -370.08, -97.03, "decreased"),
        _row("원", "PRD-00056", 232.70, 432.25, -199.54, -315.44, -83.64, "decreased"),
        _row("원", "PRD-00097", 371.28, 569.88, -198.60, -362.00, -35.20, "decreased"),
        _row("원", "PRD-00012", 223.57, 415.95, -192.38, -383.42, -1.35, "decreased"),
        _row("원", "PRD-00002", 442.76, 634.36, -191.61, -430.39, 47.18, "no_clear_diff"),
        _row("원", "PRD-00163", 200.97, 384.27, -183.30, -292.00, -74.59, "decreased"),
        _row("원", "PRD-00004", 353.28, 517.81, -164.53, -427.83, 98.76, "no_clear_diff"),
        _row("원", "PRD-00092", 139.27, 294.45, -155.18, -239.62, -70.73, "decreased"),
    ],
)

# 상품별 결제액, 비교 니트 8개
PRODUCT_SALES_COMPARISON = _sales(
    2,
    ProductConditions(
        product_group="comparison", period_from=_FROM, period_to=_TO, product_count=8
    ),
    [
        _row("원", "total", 1824.56, 3195.57, -1371.01, -1700.62, -1041.39, "decreased"),
        _row("원", "PRD-00119", 238.74, 499.12, -260.38, -388.47, -132.29, "decreased"),
        _row("원", "PRD-00048", 267.00, 500.56, -233.56, -370.08, -97.03, "decreased"),
        _row("원", "PRD-00056", 232.70, 432.25, -199.54, -315.44, -83.64, "decreased"),
        _row("원", "PRD-00097", 371.28, 569.88, -198.60, -362.00, -35.20, "decreased"),
        _row("원", "PRD-00163", 200.97, 384.27, -183.30, -292.00, -74.59, "decreased"),
        _row("원", "PRD-00092", 139.27, 294.45, -155.18, -239.62, -70.73, "decreased"),
        _row("원", "PRD-00124", 151.13, 249.83, -98.70, -173.85, -23.54, "decreased"),
        _row("원", "PRD-00036", 223.46, 265.21, -41.75, -136.00, 52.49, "no_clear_diff"),
    ],
)

# 상세 조회와 유입 경로, 비행사 상품의 홈 배너
_VIEW_ROWS = [
    _row("회", "home_banner", 0.02121, 0.21282, -0.19161, -0.20137, -0.18186, "decreased"),
    _row("회", "PRD-00163", 0.00278, 0.02854, -0.02576, -0.02842, -0.02310, "decreased"),
    _row("회", "PRD-00048", 0.00240, 0.02806, -0.02566, -0.02831, -0.02300, "decreased"),
    _row("회", "PRD-00036", 0.00262, 0.02684, -0.02422, -0.02680, -0.02163, "decreased"),
    _row("회", "PRD-00092", 0.00246, 0.02662, -0.02417, -0.02675, -0.02158, "decreased"),
    _row("회", "PRD-00119", 0.00267, 0.02625, -0.02358, -0.02613, -0.02103, "decreased"),
    _row("회", "PRD-00056", 0.00288, 0.02636, -0.02347, -0.02607, -0.02087, "decreased"),
    _row("회", "PRD-00097", 0.00283, 0.02593, -0.02310, -0.02568, -0.02052, "decreased"),
    _row("회", "PRD-00124", 0.00256, 0.02423, -0.02166, -0.02415, -0.01917, "decreased"),
    # 홈 배너로 아무도 보지 않은 상품. 0은 진짜 0이고, 구간을 계산할 수 없어 판정도 없다.
    _row("회", "PRD-00001", 0, 0, 0, None, None, None),
    _row("회", "PRD-00002", 0, 0, 0, None, None, None),
]
PRODUCT_VIEWS_HOME_BANNER = ToolResult(
    query_no=3,
    status="ok",
    rows=_VIEW_ROWS,
    product_names=_names(_VIEW_ROWS),
    shared_by_both=False,
    conditions=ProductConditions(
        product_group="non_promo",
        period_from=_FROM,
        period_to=_TO,
        entry_path="home_banner",
        product_count=174,
    ).model_dump(mode="json"),
    as_of=_AS_OF,
    sources=[
        "experiment.customer_events",
        "experiment.assignments",
        "experiment.collection_day_coverage",
    ],
    gaps=[
        Gap(
            from_=datetime(2027, 1, 25, 13, tzinfo=KST),
            to=datetime(2027, 1, 25, 16, 30, tzinfo=KST),
            arm="both",
        )
    ],
    next_action=_OMITTED,
)
