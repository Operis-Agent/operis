# Operis DB

쓰는 쪽 AI · 확인 조사팀 · 상태 목차 · 기준 문서 [기획서](../planning/01_프로젝트_기획서.md) · [업무분담표](../업무분담표.md) 4절

**이 문서가 답할 질문:** Operis는 무엇을 저장하고, 무엇을 고치지 못하게 하는가?

**관련:** 기획서 5-4, 9-1 · D25, D34, D40 · P-57, P-65, P-67, P-78 · N-02, N-05, N-15 · R-F08-1~R-F08-3

## 1. 이미 있는 테이블 20개

DB팀이 `experiment` 스키마에 만들었다.

| 묶음 | 테이블 |
|---|---|
| 등록과 실험 | `home_slots`, `banners`, `experiments`, `experiment_versions`, `experiment_arms`, `experiment_products` |
| 배정과 수집 | `assignments`, `assignment_errors`, `collection_day_coverage`, `excluded_days`, `customer_events` |
| 점검과 조사 | `daily_checks`, `daily_check_metrics`, `investigations`, `investigation_queries`, `investigation_hypotheses`, `alternative_candidates` |
| 판단과 기록 | `decisions`, `promotion_records`, `record_assets` |

## 2. 두는 곳과 쓰는 쪽 [확정] 2026.12.28

- RDS(PostgreSQL)에 둔다. [확정] 2026.12.24
- **회사 DB와 같은 데이터베이스 안에서 스키마와 계정으로 나눈다.** `experiment` 테이블이 이미 시연 상황별 DB 안에 있다. 새 테이블도 상황별 DB 안에 두면 상황을 바꿔 열어도 기록이 섞이지 않는다(N-14). 예전 설계 4.4-2는 데이터베이스까지 나누는 안이었다.
- **테이블마다 쓰는 쪽을 하나로 정한다**(예전 설계 3.2-2).

| 쓰는 쪽 | 테이블 |
|---|---|
| 쇼핑몰(DB에 직접) | `customer_events` [확정] 2026.12.24, `assignment_errors` [확정] 2026.12.28 |
| API | `assignments` [확정] 2026.12.25, `home_slots`, `banners`, `experiments`, `experiment_versions`, `experiment_arms`, `experiment_products`, `decisions`, `promotion_records`, `record_assets` |
| 점검 worker | `daily_checks`, `daily_check_metrics` |
| AI worker | `investigations`, `investigation_queries`, `investigation_hypotheses`, `alternative_candidates`, 기록 초안(새 테이블) |
| 정해야 함 | `collection_day_coverage`, `excluded_days` |

**기록 초안과 확정본을 나눈다.** [확정] 2026.12.24 (예전 설계 3.2-2) AI worker는 초안 테이블에만 쓴다. 마케터가 확인하면 API가 `promotion_records`에 저장한다. 그래서 과거 사례를 찾을 때 확인하지 않은 초안이 섞이지 않는다. 경험 관리에는 최종 결정이 저장된 기록만 보여준다(D50, R-F08-5).

## 3. 더 필요한 테이블

각 설계서 끝의 '저장할 것'을 모아 적는다. `[채우기]`를 채운 뒤 새 테이블마다 아래 카드를 쓴다.

| 저장할 것 | 요청한 문서 | 이미 있는 테이블로 되는가 | 새 테이블이나 컬럼 |
|---|---|---|---|
| 등록할 때 고른 프로모션의 번호 | [등록과 승인](registration.md) | 하나는 됨(`experiments.promotion_id`). 여러 개는 안 됨 | [확정] 2026.12.28 실험의 판과 프로모션을 잇는 작은 테이블(판 번호, 행사 번호). DB 담당자가 권한 방식이고 `experiment_products`와 같다. 시연은 행사가 하나라 급하지 않다. |
| queue(점검 queue, AI queue) | [시스템 구성](../common/system-architecture.md) | 안 됨 | [채우기] Procrastinate를 쓰면 라이브러리가 만드는 테이블을 쓴다. |
| 대화, 질문, 답변, 연결한 근거 | [질의응답](../chat/chat-agent.md) | 대부분 됨. 질문, 물은 사람, 답변, 이어받은 맥락, 대외비 표시는 `investigations`, 조회한 자료는 `investigation_queries`에 칸이 있다(2026.12.28 덤프로 확인). | 여러 질문을 한 대화로 묶는 번호 [제안] |
| 실행마다 한 줄, AI를 부를 때마다 한 줄 | [실행 기록](../evaluation/run-log.md) | 안 됨 | [채우기] 새 테이블 두 개 |
| 답변 검사에서 걸린 문장과 고친 결과 | [답변 검사](../tools/answer-check.md) | 안 됨 | [채우기] |
| 원인 후보의 예상과 반대 근거 | [State](../investigation/state.md) | `evidence` 한 칸뿐 | `investigation_hypotheses`에 두 칸을 더한다. [확정] 이름은 [채우기] |
| 원인 후보의 '확인된 문제' 표시 | [State](../investigation/state.md) | 안 됨 | [채우기] |
| AI가 제안한 최소 증가액과 이유 | [실험 설정안](../chat/experiment-plan.md) | 마케터가 정한 값(`min_lift_amount`)만 됨 | [채우기] |
| 답하지 못한 질문 | [질의응답](../chat/chat-agent.md) | [채우기] | [채우기] |
| 부탁받은 조사의 표시, 부탁한 대화 | [질의응답](../chat/chat-agent.md) 7절 | 부탁한 말과 사람은 됨(`question_text`, `asked_by`). 질문에 답한 기록과 구분은 안 됨 | [채우기] |
| 나눈 문서와 벡터 | [문서 검색](../chat/document-search.md) | 안 됨 | [채우기] |
| 기록 초안 | [기록 초안](../evaluation/record-draft.md) | 안 됨 | [채우기] 새 테이블. 이름과 컬럼은 이 문서에서 정한다. |
| 시험 계정과 직무 | [보안](../common/security.md) | 안 됨 | [채우기] |
| 채점 결과 | [채점](../evaluation/scoring.md) | 안 됨 | [채우기] 파일로 두면 필요 없다. |

**새 테이블 카드 · 복사해서 쓰기**

| 칸 | 내용 |
|---|---|
| 테이블 이름 | [채우기] |
| 한 줄이 뜻하는 것 | [채우기] [예시] AI를 한 번 부른 것 |
| 쓰는 쪽(하나만) / 읽는 쪽 | [채우기] |
| 같은 줄이 두 번 들어오지 않게 하는 값 | [채우기] |
| 고치거나 지울 수 있나 | [채우기] |
| 고객별 기록이 있나 | [채우기] 있으면 3개월 뒤 지우는 대상에 넣는다. |

| 컬럼 | 형식 | 비워도 되나 | 뜻 |
|---|---|---|---|
| [채우기] | [채우기] | [채우기] | [채우기] |

## 4. 고치지 않는 기록

- 앞선 점검, 판단, 결정은 지우지 않고 추가한다.
- DB가 이미 막는 것(2026.12.28 덤프로 확인): 승인된 판은 승인 취소만 된다(`versions_freeze`). 기록은 확인 전에 글만 고칠 수 있고 숫자와 집계 시각은 고칠 수 없다(`records_freeze`). 확인이 끝난 기록은 바꿀 수 없다.
- 최종 결정은 이유가 있어야 저장된다.
- AI의 제안과 마케터의 결정을 나눠 저장한다.

## 5. 중복과 삭제

- 3개월이 지난 고객별 기록을 지우는 함수 `purge_expired()`와 한 고객의 기록을 지우는 `purge_customer()`가 이미 있다. `purge_expired()`는 점검 worker가 부른다([시스템 구성](../common/system-architecture.md) 2절). `purge_customer()`를 부르는 쪽: [채우기]
- 새로 만드는 테이블에 고객별 기록이 있으면 이 함수가 지우지 못한다. 새 테이블에는 고객 번호를 두지 않는다. [제안]
- 같은 주문이나 행동이 두 번 들어와도 한 번만 센다(N-02).
- 고객별 기록을 3개월 뒤 지워도 합계와 결정은 남는다(N-15).

## 6. 확인하는 방법

- [ ] 설계 문서마다 끝의 '저장할 것'을 하나씩 짚었을 때, 3절에 줄이 있거나 이미 있는 테이블로 된다고 적혀 있다.
- [ ] 새 테이블마다 카드와 쓰는 쪽이 하나씩 있다.

## 아직 정하지 않은 것

- [ ] 테이블마다 컬럼 정리. 등록 전 덤프(`posong_demo_pre.sql.gz`, 2026.12.28)에 정의가 모두 들어 있다. (혼자)
- [ ] `collection_day_coverage`와 `excluded_days`를 쓰는 쪽 (혼자)
