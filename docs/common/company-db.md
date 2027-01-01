# 패션 회사 DB 읽는 법

쓰는 쪽 AI · 확인 조사팀 · 상태 초안 · 기준 문서 [기획서](../planning/01_프로젝트_기획서.md) · [업무분담표](../업무분담표.md) 4절

**이 문서가 답할 질문:** 고정된 회사 DB에서 무엇을 어떻게 읽는가?

**관련:** 기획서 4-3, 7-1, 9-1 · D29, D36 · P-26 · N-13

## 1. 원칙

- 회사 DB의 기존 테이블 40개는 바꾸지 않는다. 읽기만 한다.
- 우리가 저장하는 것은 [Operis DB](../infra-api/operis-database.md)에 둔다.

[확정] 2026.12.28

- **쓰기를 두 번 막는다.** Operis는 읽기 전용 계정으로 연결하고, 조회 코드에서도 쓰기를 막는다(예전 설계 3.4-3). 쇼핑몰은 시연용 DB에 주문을 넣으므로 계정을 따로 둔다.
- **이름을 붙여 미리 써 둔 SQL로만 읽는다**(예전 설계 2.1-3). 이 목록이 [AI 도구](../tools/tools.md)의 출발점이 된다.
- **상품과 행사는 업무 코드로 잇는다**(예전 설계 6.3-3). `PRD-00006`, `PRM-WK27-01`처럼 적힌 코드를 쓰고 이름이나 DB 내부 번호로 잇지 않는다.

## 2. 기능마다 읽을 곳 [확정] 2026.12.28

회사 DB에서 읽는 것만 적는다. 배정, 행동, 점검, 조사, 판단, 과거 기록은 [Operis DB](../infra-api/operis-database.md)의 `experiment`에 있다. 표에는 원래 테이블의 이름을 적었고, 읽을 때는 3절의 규칙을 따른다.

| 기능 | 알아낼 것 | 읽을 테이블 | 쓰는 곳 |
|---|---|---|---|
| F01, F02 등록과 설정안 | 고를 캠페인과 프로모션, 행사 상품, 할인율, 다른 행사와 상품이 겹치는지 | `marketing.campaigns`, `marketing.promotions`, `marketing.promotion_products`, `marketing.promotion_terms` | 등록 창의 목록(D48), 등록 검사 |
| | 상품 분류, 출시일, 기존 가격 | `catalog.products`, `catalog.skus`, `catalog.sku_prices` | 상품 고르기, 비교 상품 제안 |
| | A그룹의 연결 페이지 | `media.exhibitions`, `media.exhibition_promotions` | 등록 화면 |
| | 필요한 고객 수(2026.11.27~12.10의 고객별 결제액) | `oms.orders`, `oms.order_items`, `oms.order_item_adjustments` | 필요한 고객 수 계산 |
| | 14일 예상 고객 수. 최근 14일에 홈에 들어온 회원 수 | `experiment.customer_events`에서 `experiment_id`가 비어 있는 배너 노출. 등록 전 데이터는 76,555건, 회원 50,000명 | 필요한 고객 수와 비교 |
| F04, F05 지표와 점검 | 고객별 결제액 | `oms.orders`(`paid_at`), `oms.order_items`(`paid_amount`) | 지표 계산 |
| | 집계 시각까지의 취소·환불 | `oms.order_item_adjustments`(`refund_amount`, `occurred_at`) | 지표 계산 |
| | 팔린 상품이 무엇인지 | `catalog.skus`, `catalog.products` | 행사·비행사 상품 나누기 |
| | 주문이 빠진 날 | `oms.sales_day_coverage` | 집계 문제 판정 |
| F06 AI 조사 | 상품별 결제액 | F04와 같은 계산 | 도구: 상품별 결제액 |
| | 사이즈별 재고와 품절 | `wms.inventory_daily_snapshots`, `wms.stockout_periods`, `wms.inventories` | 도구: 재고와 품절 |
| | 가격 변경 | `catalog.sku_prices`, `marketing.promotion_terms` | 도구: 가격 변경 |
| | 다른 행사 | `marketing.promotions`, `marketing.promotion_products` | 도구: 다른 행사 |
| | 대안 상품의 분류, 세트 여부, 가격, 재고, 행사 편성 | `catalog.products`, `catalog.categories`, `catalog.bundle_components`, `catalog.sku_prices`, `wms.inventories`, `marketing.promotion_products` | 도구: 대안 상품(P-75) |
| F07 기록 초안 | 기존 가격과 행사 가격 | `catalog.sku_prices`, `marketing.promotion_terms` | 기록의 '기존과 가격 변동' |
| | 결과 지표 | F04와 같은 계산 | 기록의 '결과' |

- **행사 상품과 비교 상품은 승인할 때 고정한 `experiment.experiment_products`로 나눈다.** 회사 DB의 행사 상품 목록이 나중에 바뀌어도 판정 기준이 흔들리지 않는다(P-03).
- 상세 조회와 유입 경로는 회사 DB에 없다. `experiment.customer_events`에서 읽는다.
- `marketing.kpi_targets`는 읽지 않는다. 목표 금액은 서비스에 표시하지 않는다(D27).

근거: 기획서 9-1, `02_DB담당자_요청서.md` 2절, `포송 데이터 지도.html`

## 3. 기준 시각

- 원래 테이블이 아니라 기준 시각에 맞춘 뷰로 읽는다. 원래 테이블에는 행사가 끝난 뒤의 상태와 재고가 들어 있다(기획서 7-1).
- 승인, 판단, 결정을 저장하는 시각도 기준 시각으로 남긴다.

**읽는 순서** (기획서 7-1, `04_쇼핑몰화면_요청서.md` 5절)

1. 트랜잭션을 시작하고 `experiment.demo_as_of()`로 지금의 기준 시각을 얻는다. 화면에서 날짜를 골랐으면 그 시각을 쓴다([API](../infra-api/api.md) 1절). [제안] AI worker는 queue의 작업에 적힌 시각을 쓴다(API 2절). [제안] 2026.12.31
2. `SET LOCAL posong.as_of`로 그 시각을 설정한다. `SET LOCAL`은 그 트랜잭션에서만 유효해, 연결을 다시 써도 앞 요청의 시각이 남지 않는다.
3. `experiment.asof_`로 시작하는 뷰에서 읽는다.

| 원래 테이블로 읽으면 틀리는 값 | 틀리는 이유 |
|---|---|
| 캠페인과 행사의 상태 | 1월 28일 화면에 '종료'로 보인다. |
| 현재 재고 `wms.inventories` | 행사가 끝난 뒤의 재고다. |
| 품절이 풀린 시각 `wms.stockout_periods.ended_at` | 아직 일어나지 않은 재입고를 AI가 미리 안다. |

- 맞는 뷰가 없는 테이블은 발생 시각이 기준 시각보다 앞선 행만 읽는다. [확정] 2026.12.28 다만 아래 세 곳은 아직 시작하지 않은 행사도 봐야 하므로 시작일이 뒤인 행도 읽는다. [확정] 2026.12.29
  - **등록 창:** 행사 상품과 할인율
  - **설정안의 비교 상품 후보:** 행사 상품
  - **대안 상품:** 행사 상품. 할인율은 읽지 않는다. 시작 전인 행사는 `marketing.promotions`의 `starts_at`으로 찾는다.
- **우리가 저장한 점검과 조사도 기준 시각으로 거른다.** [제안] 2026.12.31 시연 DB에는 2월 3일분까지의 점검이 미리 들어 있어([시연](demo.md) 1절), 거르지 않으면 1월 28일 화면에 2월의 점검이 섞인다.
  - **점검:** `daily_checks.as_of_at`이 기준 시각과 같거나 앞선 줄만 읽는다. '자기잠식 의심'에서 가장 최근 점검은 1.28 9시에는 1.27분, 2.4 9시에는 2.3분이다.
  - **조사:** `check_id`가 가리키는 점검이 여기에 드는 것만 읽는다. queue에서 아직 기다리는 조사는 `target_date`의 점검으로 본다.
  - **판단, 최종 결정, 기록:** 저장한 시각이 기준 시각과 **같거나 앞선** 줄만 읽는다. 기록과 초안은 `as_of_at`으로 본다. 시연에서는 기준 시각이 2.4 9시에 멈춰 있어, 앞선 줄만 읽으면 방금 저장한 최종 결정이 같은 화면에서 보이지 않는다. [제안] 2026.12.31 (issue 74)
  - 점검과 조사는 `run_at`과 `started_at`으로 거르지 않는다. 미리 한꺼번에 실행하면 두 칸에는 실행할 때의 기준 시각이 들어가기 때문이다.
- **기준 시각에 맞춘 뷰는 9개다**(2026.12.28 덤프로 확인): `asof_campaigns`, `asof_promotion_status`, `asof_orders`, `asof_order_item_adjustments`, `asof_sales_day_coverage`, `asof_inventories`, `asof_inventory_daily_snapshots`, `asof_stockout_periods`, `asof_exposure_assignments`. 가격, 행사 상품, 할인율, 기획전에는 뷰가 없다.
- `experiment.demo_as_of()`는 `experiment.demo_clock`에 행이 있어야 값을 준다. 받은 덤프 가운데 `posong_demo_offset`에는 흐르는 시계가 이미 들어 있고, 나머지는 비어 있다. 그래서 시연을 시작할 때 모든 DB의 기준 시각을 다시 맞춘다.
- 장면마다의 기준 시각은 [시연](demo.md) 1절에 있다.

## 4. 빠진 자료

| 빠진 것 | 확인하는 곳 | 처리(기획서 4-4) |
|---|---|---|
| 주문 | `oms.sales_day_coverage`(`orders_complete`, `is_closed`) | '집계 문제'. 그날 결제액을 A와 B 모두에서 빼고 날짜를 표시한다. |
| 배정 | `experiment.collection_day_coverage` | 주문과 같다. |
| 행동 기록 | `experiment.collection_day_coverage` | '집계 문제'가 아니다. 매출은 비교하고 그날의 유입만 '미확인'으로 답한다. |

- **누락과 0을 다른 값으로 돌려준다.** 수집이 끝난 날에 주문이 없으면 0, 수집이 끝나지 않았으면 값을 비우고 상태를 '누락'으로 준다. 상태 이름은 [AI 도구](../tools/tools.md) 1절과 같게 쓴다. [확정] 2026.12.28

## 아직 정하지 않은 것

- [ ] 뷰가 없는 테이블(가격, 행사 상품, 할인율, 기획전)을 기준 시각으로 거르는 조회문 (혼자)
