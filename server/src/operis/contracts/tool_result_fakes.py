"""계약 1의 가짜 결과. 1.27의 원인 조사가 부르는 조회 여섯 개와, 품절이 있는 조회, 겹친 행사가
있는 조회, 가격이나 할인이 바뀐 조회 두 개다.

값은 시연 DB(posong_demo_offset)의 1.21~1.27을 기준 시각 1.28 7시로 계산한 것이라 진짜 도구도
같은 값을 내야 한다. 품절이 있는 조회는 posong_demo_wobble의 1.21~1.26을 1.27 7시로 계산했다.
겹친 행사와 가격이 오른 상품은 시연 DB에 없어 연습 문제 06과 13(docs/evaluation/practice)의 것을
썼다.
조회 번호는 model_copy(update={"query_no": 5})로 바꿔 쓴다.
"""

from datetime import date, datetime

from pydantic import JsonValue

from operis.contracts.tool_result import (
    KST,
    Diff,
    Gap,
    ProductConditions,
    ProductGroup,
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
    "PRD-00003": "디어맨션 에어 롱패딩 26W",
    "PRD-00004": "그레이독 캐시미어 블렌드 코트",
    "PRD-00005": "헨더필드 유틸리티 숏패딩",
    "PRD-00006": "디어맨션 램스울 크루넥 니트",
    "PRD-00007": "디어맨션 롱패딩+니트 세트",
    "PRD-00008": "로우키클럽 헤비웨이트 후디",
    "PRD-00009": "하프돔 오버핏 후디",
    "PRD-00012": "오크앤로우 다운 롱패딩",
    "PRD-00015": "디어맨션 롱패딩+패딩 베스트 세트",
    "PRD-00031": "스텝모어 첼시 부츠",
    "PRD-00036": "타일러웍스 메리노 터틀넥 니트",
    "PRD-00048": "시에나로 케이블 풀오버 니트",
    "PRD-00056": "레이어드온 케이블 풀오버 니트",
    "PRD-00070": "솔트앤솔 첼시 부츠",
    "PRD-00092": "루프탄 캐시미어 블렌드 가디건",
    "PRD-00097": "헨더필드 메리노 터틀넥 니트",
    "PRD-00102": "코튼무드 캐시미어 블렌드 가디건",
    "PRD-00110": "스틸웨이브 메리노 터틀넥 니트",
    "PRD-00112": "보네르 캐시미어 블렌드 가디건",
    "PRD-00117": "하루결 케이블 풀오버 니트",
    "PRD-00119": "플로앤 케이블 풀오버 니트",
    "PRD-00124": "누벨리에 케이블 풀오버 니트",
    "PRD-00135": "워크어라운드 첼시 부츠",
    "PRD-00145": "그라운드업 첼시 부츠",
    "PRD-00159": "노던레인 메리노 터틀넥 니트",
    "PRD-00163": "디어맨션 메리노 터틀넥 니트",
    "PRD-00171": "미드나잇런 첼시 부츠",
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


def _stock_row(
    row_key: str, stock_by_size: dict[str, JsonValue], stockouts: list[JsonValue] | None
) -> ResultRow:
    return ResultRow(
        row_key=row_key,
        status="ok",
        values={"stockouts": stockouts, "stock_by_size": stock_by_size},
        unit="개",
        diff=None,
        verdict=None,
    )


def _stock(query_no: int, period_to: date, as_of: datetime, rows: list[ResultRow]) -> ToolResult:
    return ToolResult(
        query_no=query_no,
        status="ok",
        rows=rows,
        product_names=_names(rows),
        shared_by_both=True,
        conditions=ProductConditions(
            product_group="non_promo", period_from=_FROM, period_to=period_to, product_count=174
        ).model_dump(mode="json"),
        as_of=as_of,
        sources=[
            "experiment.asof_stockout_periods",
            "experiment.asof_inventories",
            "catalog.skus",
        ],
        gaps=None,
        next_action=(
            "PRD-00007, PRD-00015에는 재고 기록이 없는 옵션이 있어 품절이었는지 모릅니다. "
            "품절이 없었다는 뜻이 아닙니다. 상품 164개를 생략했습니다. "
            "그 가운데 164개는 이 기간에 품절이 없었습니다."
        ),
    )


# 세트 상품은 재고 기록이 없다. None은 모름이고, 품절이 없었으면 빈 목록이다.
_NO_RECORD: dict[str, JsonValue] = {"L": None, "M": None, "XL": None}

# 재고와 품절, 비행사 상품. 품절이 없다
STOCK_NON_PROMO = _stock(
    4,
    _TO,
    _AS_OF,
    [
        _stock_row("PRD-00007", _NO_RECORD, None),
        _stock_row("PRD-00015", _NO_RECORD, None),
        _stock_row("PRD-00001", {"L": 155, "M": 193, "XL": 156}, []),
        _stock_row("PRD-00002", {"L": 55, "M": 80, "XL": 47}, []),
        _stock_row("PRD-00003", {"L": 49, "M": 66, "XL": 67}, []),
        _stock_row("PRD-00004", {"L": 52, "M": 55, "XL": 37}, []),
        _stock_row("PRD-00005", {"L": 77, "M": 83, "XL": 62}, []),
        _stock_row("PRD-00006", {"L": 78, "M": 79, "XL": 38}, []),
        _stock_row("PRD-00008", {"L": 85, "M": 103, "XL": 56}, []),
        _stock_row("PRD-00009", {"L": 68, "M": 62, "XL": 58}, []),
    ],
)

# 재고와 품절, '잠깐 흔들림'의 비행사 상품. 베이지 M이 아직 품절이다
STOCK_SOLD_OUT = _stock(
    1,
    date(2027, 1, 26),
    datetime(2027, 1, 27, 7, tzinfo=KST),
    [
        _stock_row(
            "PRD-00163",
            {"L": 491, "M": 0, "XL": 434},
            [
                {
                    "color_code": "BEIGE",
                    "size_code": "M",
                    "started_at": "2027-01-26T09:34:31+09:00",
                    "ended_at": None,
                }
            ],
        ),
        _stock_row("PRD-00007", _NO_RECORD, None),
        _stock_row("PRD-00015", _NO_RECORD, None),
        _stock_row("PRD-00001", {"L": 176, "M": 149, "XL": 165}, []),
        _stock_row("PRD-00002", {"L": 66, "M": 104, "XL": 74}, []),
        _stock_row("PRD-00003", {"L": 74, "M": 70, "XL": 60}, []),
        _stock_row("PRD-00004", {"L": 45, "M": 84, "XL": 46}, []),
        _stock_row("PRD-00005", {"L": 67, "M": 84, "XL": 41}, []),
        _stock_row("PRD-00006", {"L": 81, "M": 82, "XL": 52}, []),
        _stock_row("PRD-00008", {"L": 85, "M": 83, "XL": 80}, []),
    ],
)


def _other_promotions(
    query_no: int,
    period_to: date,
    as_of: datetime,
    rows: list[ResultRow],
    product_codes: list[str],
    next_action: str | None,
) -> ToolResult:
    return ToolResult(
        query_no=query_no,
        status="ok",
        rows=rows,
        product_names={code: _NAMES[code] for code in product_codes},
        shared_by_both=True,
        conditions=ProductConditions(
            product_group="non_promo", period_from=_FROM, period_to=period_to, product_count=174
        ).model_dump(mode="json"),
        as_of=as_of,
        sources=[
            "marketing.promotions",
            "marketing.promotion_products",
            "marketing.promotion_status_periods",
        ],
        gaps=None,
        next_action=next_action,
    )


# 다른 행사, 비행사 상품. 겹친 행사가 없다
OTHER_PROMOTIONS_NONE = _other_promotions(
    5, _TO, _AS_OF, [], [], "고른 상품 174개는 이 기간에 다른 행사에 들지 않았습니다."
)

_BOOTS = ["PRD-00031", "PRD-00070", "PRD-00135", "PRD-00145", "PRD-00171"]

# 다른 행사, 연습 문제 06의 비행사 상품. 부츠 5개가 1.28부터 다른 행사에 들었다
OTHER_PROMOTIONS_BOOTS = _other_promotions(
    1,
    date(2027, 1, 31),
    datetime(2027, 2, 1, 7, tzinfo=KST),
    [
        ResultRow(
            row_key="PRM-PRACTICE-06",
            status="ok",
            values={
                "promotion_name": "겨울 신발 모아 보기",
                "starts_at": "2027-01-28T00:00:00+09:00",
                "ends_at": "2027-02-04T00:00:00+09:00",
                "product_codes": [*_BOOTS],
            },
            unit=None,
            diff=None,
            verdict=None,
        )
    ],
    _BOOTS,
    None,
)


def _price_changes(
    query_no: int,
    product_group: ProductGroup,
    product_count: int,
    rows: list[ResultRow],
    next_action: str | None,
) -> ToolResult:
    return ToolResult(
        query_no=query_no,
        status="ok",
        rows=rows,
        product_names=_names(rows),
        shared_by_both=True,
        conditions=ProductConditions(
            product_group=product_group,
            period_from=_FROM,
            period_to=_TO,
            product_count=product_count,
        ).model_dump(mode="json"),
        as_of=_AS_OF,
        sources=[
            "catalog.sku_prices",
            "catalog.skus",
            "marketing.promotion_terms",
            "marketing.promotion_products",
            "marketing.promotion_status_periods",
            "marketing.promotions",
            "experiment.experiment_products",
        ],
        gaps=None,
        next_action=next_action,
    )


def _price_row(
    product_code: str,
    unit_price: int,
    discount_rate: int,
    unit_price_changes: list[JsonValue],
    discount_changes: list[JsonValue],
) -> ResultRow:
    return ResultRow(
        row_key=product_code,
        status="ok",
        values={
            "unit_price": unit_price,
            "discount_rate": discount_rate,
            "unit_price_changes": unit_price_changes,
            "discount_changes": discount_changes,
        },
        unit=None,
        diff=None,
        verdict=None,
    )


# 가격 변경, 비행사 상품. 바뀐 상품이 없다
PRICE_CHANGES_NONE = _price_changes(
    6,
    "non_promo",
    174,
    [],
    "고른 상품 174개는 이 기간에 할인 전 가격과 할인율이 바뀌지 않았습니다.",
)

# 가격 변경, 행사 상품. 행사와 함께 15% 할인이 시작했다. 정해진 할인이라 가격 오류가 아니다
PRICE_CHANGES_PLANNED = _price_changes(
    1,
    "promo",
    5,
    [
        _price_row(
            code,
            unit_price,
            15,
            [],
            [
                {
                    "changed_at": "2027-01-21T00:00:00+09:00",
                    "before": 0,
                    "after": 15,
                    "is_planned": True,
                }
            ],
        )
        for code, unit_price in [
            ("PRD-00102", 79000),
            ("PRD-00110", 99000),
            ("PRD-00112", 99000),
            ("PRD-00117", 129000),
            ("PRD-00159", 129000),
        ]
    ],
    None,
)

# 가격 변경, 연습 문제 13의 비행사 상품. 비교 니트 하나의 할인 전 가격이 1.27부터 올랐다
PRICE_CHANGES_RAISED = _price_changes(
    1,
    "non_promo",
    174,
    [
        _price_row(
            "PRD-00056",
            108900,
            0,
            [
                {
                    "changed_at": "2027-01-27T00:00:00+09:00",
                    "before": 99000,
                    "after": 108900,
                    "options": [
                        {"color_code": "IVORY", "size_code": size} for size in ("L", "M", "S")
                    ],
                }
            ],
            [],
        )
    ],
    None,
)
