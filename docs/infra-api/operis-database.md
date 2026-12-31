# Operis DB

쓰는 쪽 AI · 확인 조사팀 · 상태 초안 · 기준 문서 [기획서](../planning/01_프로젝트_기획서.md) · [업무분담표](../업무분담표.md) 4절

**이 문서가 답할 질문:** Operis는 무엇을 저장하고, 무엇을 고치지 못하게 하는가?

**관련:** 기획서 5-4, 9-1 · D25, D34, D40 · P-57, P-65, P-67, P-78 · N-02, N-05, N-15 · R-F08-1~R-F08-3

## 1. 이미 있는 테이블 20개

DB팀이 `experiment` 스키마에 만들었다. 이 밖에 시연 시각을 두는 `demo_clock`이 있다.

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
| API | `assignments` [확정] 2026.12.25, `home_slots`, `banners`, `experiments`, `experiment_versions`, `experiment_arms`, `experiment_products`, `decisions`, `promotion_records`, `record_assets`, `excluded_days` [제안], 새 테이블 `experiment_version_promotions`, `conversations`, `users`, `removed_products` |
| 점검 worker | `daily_checks`, `daily_check_metrics` |
| AI worker | `investigations`, `investigation_queries`, `investigation_hypotheses`, `alternative_candidates`, 새 테이블 `runs`, `calls`, `answer_check_failures`, `experiment_plan_drafts`, `record_drafts`. `conversations`는 부탁한 조사를 접수할 때 조사 업무의 줄만 [제안] 2026.12.31 |
| Operis는 읽기만 함 [제안] 2026.12.29 | `collection_day_coverage`. 시연 덤프에 채워져 있고, 고장 시험용 값은 시험 데이터를 만들 때 넣는다. |
| 문서를 넣는 코드(`ingestion`) [제안] | 새 테이블 `document_chunks`, `substitute_confirmations` |

**기록 초안과 확정본을 나눈다.** [확정] 2026.12.24 (예전 설계 3.2-2) AI worker는 초안 테이블에만 쓴다. 마케터가 처음 고쳐 [저장]을 누르거나 고치지 않고 확인하면 API가 `promotion_records`로 옮긴다. [제안] 2026.12.29 예전에는 확인할 때만 저장한다고 정했는데, 화면에서 [저장]이 [확인 완료]보다 먼저라 고친 글을 둘 곳이 필요해 바꾼다. 과거 사례를 찾을 때는 최종 결정까지 저장한 기록만 보므로 확인하지 않은 글이 섞이지 않는다. 경험 관리에는 최종 결정이 저장된 기록만 보여준다(D50, R-F08-5).

## 3. 더 필요한 테이블과 칸

각 설계서 끝의 '저장할 것'을 모았다. **[확정]은 계약이나 회의에서 정한 것이고, 나머지 이름과 형식은 [제안]이다.** 새 테이블도 모두 `experiment` 스키마에 둔다.

| 저장할 것 | 요청한 문서 | 넣을 곳 |
|---|---|---|
| 조사와 질문의 구분, 작업 번호, 부탁한 대화 | [State](../investigation/state.md), [질의응답](../chat/chat-agent.md) 7절 | 3-1 `investigations` [확정] 2026.12.29 |
| 원인 후보의 예상, 반대 근거, 확인된 문제, 미확인인 이유 | [State](../investigation/state.md) | 3-1 `investigation_hypotheses` [확정] 2026.12.29 |
| 문장마다 붙은 근거 | [State](../investigation/state.md) 3절 | 3-1 `investigations.sentences` [제안] 2026.12.29 |
| 도구가 걸린 시간 | [실행 기록](../evaluation/run-log.md), [도구](../tools/tools.md) | 3-1 `investigation_queries` [확정] 2026.12.29 |
| 어느 그룹의 기록이 빠졌는지 | [도구](../tools/tools.md) 1절 | 3-1 `collection_day_coverage` [제안] 이슈 #5 |
| 실행마다 한 줄, AI를 부를 때마다 한 줄 | [실행 기록](../evaluation/run-log.md) | 3-2 `runs`, `calls` [확정] 2026.12.29 |
| 등록할 때 고른 프로모션의 번호 | [등록과 승인](registration.md) | 3-2 `experiment_version_promotions` [확정] 2026.12.28 DB 담당자가 권한 방식이다. 시연은 행사가 하나라 급하지 않다. |
| 대화 번호, 창의 대화와 Agent 업무의 구분, 조사 업무의 실험, 끝낸 업무 표시, '할 일 남음' 점 | [질의응답](../chat/chat-agent.md) | 3-2 `conversations` |
| 답변 검사에서 걸린 문장과 고친 결과 | [답변 검사](../tools/answer-check.md) | 3-2 `answer_check_failures` |
| AI가 제안한 최소 증가액과 이유 | [실험 설정안](../chat/experiment-plan.md) | 3-2 `experiment_plan_drafts` |
| AI가 고친 항목과, 마지막으로 설정안에 넣은 제안의 번호 | [API](api.md) 4절 '수정 요청' | 3-2 `experiment_plan_drafts.changes`, 3-1 `experiment_versions.applied_draft_no` [제안] 2026.12.29 |
| 승인할 때의 지표와 권장을 고르는 순서 | [실험 설정안](../chat/experiment-plan.md) | 3-1 `experiment_versions.decision_criteria` [제안] 2026.12.29 |
| 행사 상품마다 승인한 할인율 | [등록과 승인](registration.md), [도구](../tools/tools.md) | 3-1 `experiment_products.discount_bps` [제안] 2026.12.29 |
| 기록 초안 | [기록 초안](../evaluation/record-draft.md) | 3-2 `record_drafts` |
| 품절로 내린 상품과 시각(P-03) | [기록 초안](../evaluation/record-draft.md) | 3-2 `removed_products` |
| 「대체 상품 확인 기록」을 옮긴 표 | [대안 상품](../tools/alternative-products.md) | 3-2 `substitute_confirmations` |
| 나눈 문서와 벡터 | [문서 검색](../chat/document-search.md) | 3-2 `document_chunks` |
| 시험 계정과 직무 | [보안](../common/security.md) | 3-2 `users` |
| 로그인할 때 쓰는 이메일과 화면에 보일 이름 | [API](api.md) 4절 '로그인' | 3-2 `users` [제안] 2026.12.29 |
| 질문, 물은 사람, 답변, 이어받은 값, 조회한 자료 | [질의응답](../chat/chat-agent.md) | 이미 있는 `investigations`, `investigation_queries`로 된다. |
| AI가 응답하지 않아 답하지 못한 질문 | [질의응답](../chat/chat-agent.md) 5절 | 이미 있는 칸으로 된다. `answer_text`는 `null`, `stop_reason`은 `failed`이고 `finished_at`을 함께 채운다. |
| 자료가 없어 답하지 못한 질문 | [질의응답](../chat/chat-agent.md) | 이미 있는 `stop_reason`의 `no_more_data`로 찾는다. 볼 자료가 없다고만 답한 질문에만 쓰고, 일부라도 답했으면 `explained`로 둔다. 새 테이블은 만들지 않는다. |
| queue(점검 queue, AI queue) | [시스템 구성](../common/system-architecture.md) | Procrastinate가 만드는 테이블을 쓴다. |
| 채점 결과 | [채점](../evaluation/scoring.md) | 파일로 두고 테이블은 만들지 않는다. 시연 DB를 되돌리면 함께 지워지기 때문이다. |
| 행사 중에 저장한 상세 페이지 화면과 부가 자료 | [화면](../data-dashboard/screens.md) | 이미 있는 `record_assets`로 된다. |

**번호와 시각을 적는 규칙**

- 번호는 이미 있는 테이블처럼 `bigint`로 둔다. 계약 6에서 비워 둔 형식은 `experiment_id`, `conversation_id`, `job_id`가 `bigint`, `requested_by`가 `text`다. `job_id`는 Procrastinate의 작업 번호와 같은 형식이다(3.12.0의 테이블 정의로 확인).
- `job_id`에는 외래 키를 걸지 않는다. queue의 테이블은 라이브러리가 지울 수 있다.
- **걸린 시간을 재거나 앞뒤를 가리는 칸에는 실제 시각을 넣는다.** 시연에서 기준 시각을 고정하면 `experiment.clock()`이 늘 같은 값을 주기 때문이다. `runs`의 `queued_at`, `started_at`, `ended_at`과 `conversations.last_viewed_at`이 그렇고, `experiment.clock()`을 쓰지 않는다. 그 밖의 시각은 이미 있는 테이블처럼 `experiment.clock()`을 쓴다.
- **AI의 읽기 전용 계정(`AI_DB_URL`)에는 도구가 읽는 새 테이블을 읽을 권한만 준다.** [제안] 2026.12.29 `experiment_version_promotions`, `experiment_plan_drafts`, `substitute_confirmations`, `document_chunks`다. 빠지면 도구가 '권한 없음'을 돌려준다. 비밀번호가 든 `users`와, 볼 수 없는 문서의 내용이 들어 있을 수 있는 `answer_check_failures`에는 주지 않는다. 도구가 읽는 새 테이블이 늘면 권한도 함께 더한다.
- **시연 DB에는 이 절의 변경을 처음 상태의 덤프를 만들 때 한 번만 적용한다.** [제안] 2026.12.29 받은 덤프에는 새 칸과 새 테이블이 없다. 이 절을 적용하고 `document_chunks`, `substitute_confirmations`, `users`의 내용까지 넣은 덤프를 상황마다 하나씩 만들어 둔다. 되돌릴 때는 만들어 둔 덤프만 다시 넣고 이 절을 다시 적용하지 않는다. 이 절의 칸이나 테이블이 바뀌면 덤프를 다시 만든다. 순서는 [배포](deployment.md) 5절에 있다.
- **시험용 사본은 처음 상태의 덤프로 만들지 않는다.** [제안] 2026.12.29 미리 저장한 조사가 들어 있어 남은 의문이 문제 풀이에 섞인다. 받은 덤프에 이 절의 변경을 적용하고, 도구가 읽는 `document_chunks`와 `substitute_confirmations`의 내용까지만 넣는다([시험 문제](../evaluation/test-cases.md) 3절).

### 3-1. 이미 있는 테이블에 더할 칸

| 테이블 | 칸 | 형식 | 비워도 되나 | 뜻과 조건 |
|---|---|---|---|---|
| `investigations` | `kind` | `text` | 아니요 | `investigation`(조사), `chat_answer`(질문에 답한 기록) |
| | `job_id` | `bigint` | 예 | queue를 거치지 않았으면 `null` |
| | `conversation_id` | `bigint` | 예 | `conversations`를 가리킨다. 점검이 시작한 조사는 `null` |
| | `sentences` | `jsonb` | 예 | 답변 검사를 통과한 문장. 계약 4의 `{text, kind, refs, unverified_reason}[]`. 끝나지 않았거나 실패했으면 `null` |
| `investigation_queries` | `duration_ms` | `integer` | 아니요 | 0 이상. 다시 시도한 시간까지 더한다. 추가만 되는 테이블이라 조회 결과와 함께 한 번에 넣는다. |
| `investigation_hypotheses` | `expected` | `text` | 아니요 | 자료를 보기 전에 적은 예상 |
| | `evidence` | `text`에서 `jsonb`로 | 아니요 | `{refs, note}` |
| | `counter_evidence` | `jsonb` | 아니요 | `{result, refs, note}` |
| | `confirmed_issues` | `jsonb` | 아니요 | `{issue_type, product_code, refs}[]`. 없으면 `[]` |
| | `unverified_reason` | `text` | 예 | 계약 3의 여섯 값. `status`가 `unverified`가 아니거나 볼 수 있는 도구가 없는 후보면 `null` |
| `experiment_versions` | `decision_criteria` | `jsonb` | 승인 전에만 | `{metrics, rules}`. `metrics`는 판정에 쓰는 지표의 목록이고 이름은 `daily_check_metrics.metric`과 같다(`promo`, `total`, `nonpromo`). `rules`는 [종료 후 권장](../data-dashboard/final-recommendation.md) 1절의 순서를 차례로 적은 글 목록이다. 코드가 승인할 때 넣는다. |
| | `applied_draft_no` | `integer` | 예 | 마지막으로 설정안에 넣은 AI 제안의 번호(`experiment_plan_drafts.draft_no`). 아직 넣은 것이 없으면 `null` |
| `experiment_products` | `discount_bps` | `integer` | 비교 상품만 | 행사 상품의 승인한 할인율. 단위와 범위는 `experiment_versions.discount_bps`와 같다. 0~10000이고 15%는 1500이다. 할인이 없는 행사 상품은 `0`, 비교 상품은 `null`이다. |
| `collection_day_coverage` | `arm_code` | `text` | 아니요 | `A`, `B`. 기본 키에 넣는다. |

- **`investigations`의 조건 [제안]:** `chat_answer`는 `question_text`와 `conversation_id`가 있어야 한다. `investigation`은 `check_id`가 있어야 한다. 점검한 날이 없으면 조사를 맡기지 않기 때문이다(계약 6).
- **끊긴 조사를 다시 실행하면 새 줄을 넣는다.** [제안] 2026.12.29 AI worker가 먼저 `job_id`가 같고 끝나지 않은 조사를 `stop_reason: failed`로 닫고, 그 실행의 `runs`에도 `investigation_id`, `ended_at`, `result: failed`를 함께 채운다. `ended_at`은 닫은 실제 시각이다. `result`만 채우면 DB가 거절해 조사도 닫히지 않는다(3-2절). [제안] 2026.12.31 (issue 74) 닫기와 새 줄 넣기는 한 트랜잭션에서 한다. 그래서 `job_id`가 같은 조사가 여러 줄일 수 있고, 중복을 막지 않는다. 가장 나중에 만든 줄이 그 작업의 결과다. 다시 실행되지 않은 줄을 닫는 방법은 [조사 순서](../investigation/flow.md) 6절에 있다.
- 받은 시연 덤프 다섯 개에는 조사 기록이 한 줄도 없다(2026.12.29 확인). 그래서 비울 수 없는 칸을 더해도 옮길 값이 없다.
- **`decision_criteria`에는 다른 칸에 없는 기준만 넣는다.** [제안] 2026.12.29 95% 신뢰구간(`confidence_bps`), 알림까지 이어지는 3일(`alert_streak_days`), 배정 비율의 0.1%(`srm_rule`), 필요한 고객 수의 80%(`power_bps`)는 `experiment_versions`에 이미 칸이 있다. 두 곳에 두면 값이 서로 달라질 수 있다. 기준을 보여줄 때는 이 칸들과 함께 읽는다.
- **이미 승인된 실험의 `decision_criteria`는 칸을 더할 때 기본값으로 채운다.** [제안] 2026.12.29 승인한 판은 DB가 고치지 못하게 막아 나중에 넣을 수 없다. 채운 뒤 기본값을 지우고, 승인했으면 비울 수 없다는 조건을 건다. 시연 DB '자기잠식 의심'의 사본에서 이 순서로 되는 것을 확인했다.
- **승인을 취소해 새 판을 만들 때 `applied_draft_no`도 옮긴다.** [제안] 2026.12.29 비어 있으면 API가 이미 넣은 제안을 다시 넣어, 마케터가 직접 고친 값을 덮을 수 있다([API](api.md) 4절). 이미 승인된 시연 실험은 AI의 제안이 없으므로 `null`로 둔다.
- **승인한 할인율은 늘 `experiment_products.discount_bps`에서 읽는다.** [제안] 2026.12.29 한 프로모션 안에서도 상품마다 할인율이 다르다. 시연 DB의 '아우터 특가'는 15%, 20%, 25%이고, 할인이 없는 상품이 섞인 행사도 있다. `experiment_versions.discount_bps`에는 행사 상품의 할인율이 모두 같을 때만 그 값을 넣고, 다르면 `null`로 둔다.
- **이미 승인된 실험의 상품 할인율은 칸의 형식을 바꾸는 명령(`ALTER COLUMN ... TYPE ... USING`)으로 채운다.** [제안] 2026.12.29 승인한 판의 상품은 `UPDATE`가 막히고, 기본값으로 채우면 비교 상품에도 값이 들어간다. 시연 DB '자기잠식 의심'의 사본에서 행사 상품 5개에만 1500이 들어가고, 그 뒤에는 고치지 못하는 것을 확인했다.
- **`collection_day_coverage`는 그룹마다 한 줄을 둔다.** 이미 있는 줄은 A와 B 두 줄로 나눈다. `both`는 저장하지 않고, 빠진 시간이 같으면 도구가 `both`로 합친다. 이 테이블을 읽는 조회문은 그룹까지 맞춰야 같은 날을 두 번 세지 않는다.

### 3-2. 새 테이블

**어느 테이블에도 고객 번호를 두지 않는다.** 그래서 3개월 뒤 지우는 대상이 아니다.

| 테이블 | 한 줄이 뜻하는 것 | 쓰는 쪽 | 읽는 쪽 | 같은 줄을 막는 값 | 고치거나 지울 수 있나 |
|---|---|---|---|---|---|
| `runs` | AI가 작업을 한 번 처리한 것 | AI worker | 채점, 속도 측정 | `run_id` | 끝날 때 `investigation_id`, `ended_at`, `result`만 채운다. |
| `calls` | AI를 한 번 부른 것 | AI worker | 채점, 속도 측정 | `run_id`, `seq_no` | 추가만 |
| `answer_check_failures` | 답변 검사에 한 번 걸린 것 | AI worker | 채점 | `run_id`, `round`, `sentence_index`, `check_name` | 추가만 |
| `conversations` | 대화 하나. AI Assistant 창의 대화이거나 Agent 업무다. | API, AI worker(부탁한 조사를 접수할 때만) | API, AI worker | `conversation_id` | 완료 표시와 마지막으로 본 시각만 고친다. |
| `experiment_version_promotions` | 실험의 판 하나에 고른 프로모션 하나 | API | API, AI worker, 점검 worker | `version_id`, `promotion_id` | 승인 전에만. `experiment_products`와 같은 트리거를 건다. |
| `experiment_plan_drafts` | AI가 설정안을 한 번 제안한 것 | AI worker | API | `experiment_id`, `draft_no` | 추가만. 수정 요청을 받으면 새 줄을 넣는다. |
| `record_drafts` | 실험 하나의 AI 기록 초안 | AI worker | API | `experiment_id` | 추가만. 한 번만 만든다(P-61). |
| `removed_products` | 품절로 추천 영역에서 내린 상품 하나 | API | AI worker, API | `experiment_id`, `product_id` | 추가만 |
| `substitute_confirmations` | 「대체 상품 확인 기록」의 한 줄 | 문서를 넣는 코드 | 대안 상품 도구 | `doc_as_of`, `confirmation_code` | 새 판은 새 줄로 넣는다. |
| `document_chunks` | 검색할 문서 조각 하나 | 문서를 넣는 코드 | 문서 검색 | `row_key`, `chunk_no` | 원본에서 언제든 다시 만든다. |
| `users` | 시험 계정 하나 | API | API | `user_id` | 시연에서는 세 줄을 미리 넣는다. |

**`runs`** [확정] 2026.12.29 뜻은 [실행 기록](../evaluation/run-log.md) 1절에 있다.

| 칸 | 형식 | 비워도 되나 | 조건 |
|---|---|---|---|
| `run_id` | `bigint` | 아니요 | 기본 키 |
| `job_id` | `bigint` | 예 | |
| `investigation_id` | `bigint` | 예 | `investigations`를 가리킨다. |
| `experiment_id` | `bigint` | 예 | [제안] 2026.12.29 어느 실험의 작업인지. `job`이 `experiment_plan`이나 `record_draft`이면 꼭 채운다. 계약 8 v2에 들어 있다. |
| `job` | `text` | 아니요 | `investigation`, `chat`, `experiment_plan`, `record_draft`, `auto_scoring` |
| `as_of` | `timestamptz` | 아니요 | 기준 시각. 작업에 적힌 `as_of`를 옮긴다. 조사는 `target_date` 다음 날 오전 7시다([API](api.md) 2절). |
| `queued_at`, `started_at`, `ended_at` | `timestamptz` | 예 | 실제 시각 |
| `result` | `text` | 예 | `done`, `failed`. `ended_at`과 함께 비거나 함께 찬다. |

- **설정안이나 기록 초안이 아직 없을 때** 화면은 같은 `experiment_id`와 `job`의 가장 최근 줄을 본다. [제안] `ended_at`이 비어 있으면 쓰는 중이고, `result`가 `failed`이면 쓰지 못한 것이다. 줄이 없으면 아직 시작하지 않았다.
- `queued_at`은 queue 라이브러리가 남긴 시각을 AI worker가 옮긴다. [제안] Procrastinate는 작업을 넣은 시각을 `procrastinate_events`에 남긴다.

**`calls`** [확정] 2026.12.29

| 칸 | 형식 | 비워도 되나 | 조건 |
|---|---|---|---|
| `run_id`, `seq_no` | `bigint`, `integer` | 아니요 | 둘이 기본 키. `seq_no`는 1부터 |
| `step`, `model`, `prompt_name`, `prompt_version` | `text` | 아니요 | |
| `task` | `text` | 아니요 | 계약 2의 여섯 값 |
| `tokens_in`, `tokens_out` | `integer` | 예 | 0 이상 |
| `latency_ms` | `integer` | 아니요 | 0 이상 |
| `status` | `text` | 아니요 | 계약 2의 여섯 값 |
| `request_body` | `jsonb` | 아니요 | 고객별 기록은 넣지 않는다(P-72). |
| `response_body` | `jsonb` | 예 | 답을 받지 못했으면 `null` |

**`answer_check_failures`** [제안]

| 칸 | 형식 | 비워도 되나 | 조건 |
|---|---|---|---|
| `failure_id` | `bigint` | 아니요 | 기본 키 |
| `run_id` | `bigint` | 아니요 | `runs`를 가리킨다. 조사, 대화, 설정안, 기록 초안에 모두 쓰려고 조사 번호 대신 둔다. |
| `round` | `integer` | 아니요 | 1은 첫 검사, 2는 고친 뒤의 검사 |
| `sentence_index` | `integer` | 예 | 답 전체가 걸렸으면 `null` |
| `sentence_text` | `text` | 예 | 걸린 문장. 답 전체가 걸렸으면 `null` |
| `check_name` | `text` | 아니요 | 계약 4의 `check` 여섯 값 |
| `reason` | `text` | 아니요 | |
| `chosen_action` | `text` | 예 | `requery`, `soften`, `mark_unverified`. 코드가 뺐으면 `null` |
| `fixed_text` | `text` | 예 | 고친 문장. 뺐으면 `null` |

- **AI가 고치거나 코드가 뺀 뒤에 한 번에 넣는다.** 추가만 되는 표라 `chosen_action`과 `fixed_text`를 나중에 채울 수 없다.
- 같은 줄은 `UNIQUE NULLS NOT DISTINCT (run_id, round, sentence_index, check_name)`으로 막는다. 답 전체가 걸려 `sentence_index`가 `null`인 줄도 두 번 들어가지 않는다.
- 걸린 문장에는 볼 수 없는 문서의 내용이 들어 있을 수 있다. **API와 화면에는 내보내지 않는다.**

**`conversations`** [제안]

| 칸 | 형식 | 비워도 되나 | 조건 |
|---|---|---|---|
| `conversation_id` | `bigint` | 아니요 | 기본 키. 첫 질문을 queue에 넣기 전에 API가 만든다. |
| `kind` | `text` | 아니요 | `assistant`(AI Assistant 창의 대화), `task`(Agent 업무). 채팅 목록에는 `task`만 보인다. |
| `experiment_id` | `bigint` | 예 | 자기잠식 조사 업무(TK-03)면 조사하는 실험의 번호. 다른 업무와 창의 대화는 `null`이다. 값이 있으면 `kind`는 `task`여야 하고, 같은 실험의 줄은 하나만 둔다. |
| `title` | `text` | 아니요 | 채팅 목록에 보일 제목 |
| `created_by` | `text` | 예 | `users.user_id`와 같은 값. 알림 때문에 만든 조사 업무는 만든 사람이 없어 `null` |
| `created_at` | `timestamptz` | 아니요 | |
| `completed_at` | `timestamptz` | 예 | [업무 완료로 표시]를 누른 시각. 다시 진행 중으로 바꾸면 `null` |
| `last_viewed_at` | `timestamptz` | 예 | 실제 시각. '할 일 남음' 점을 켜고 끄는 데 쓴다(아래). |

**'할 일 남음' 점을 켜는 조건** [제안] 2026.12.29 `experiment_id`가 있는 줄(조사 업무)에만 켠다. 같은 실험의 조사(`investigations.kind`가 `investigation`) 가운데 아래 하나에 해당하고, `runs.ended_at`이 `last_viewed_at`보다 늦은 것이 있을 때다. `last_viewed_at`이 `null`이면 아직 보지 않은 것이므로 해당하는 조사가 있으면 켠다.

- 마케터가 부탁한 조사: `conversation_id`가 있다.
- 알림이 뜬 날의 조사: `check_id`가 가리키는 `daily_checks.alert_sent`가 `true`다.

'관찰 필요'만 뜬 날의 아침 조사로는 켜지 않는다(R-F05-3). 부탁한 대화에서 결과를 봤을 때도 조사 업무 줄의 `last_viewed_at`을 고친다([질의응답](../chat/chat-agent.md) 7절).

- **조사 업무의 줄은 대부분 API가 만든다.** [제안] 2026.12.29 알림이 뜬 실험의 줄이 없으면 채팅 목록을 읽을 때 만들고, 조사 화면(TK-03)에서 처음 물었는데 줄이 없으면 그때 만든다([API](api.md) 4절). **마케터가 부탁한 조사를 접수할 때만 AI worker가 만든다.** 접수하고 queue에 넣는 것이 API가 아니라 대화 에이전트이기 때문이다. queue에 넣는 것과 한 트랜잭션에서 하고, `created_by`에는 부탁한 사람을 넣는다. 이미 줄이 있는데 '업무 완료'였으면 `completed_at`을 비운다. [제안] 2026.12.31 (issue 74) 점검 worker는 이 표에 쓰지 않는다. 같은 실험의 줄을 DB가 하나로 막으므로 동시에 만들어도 둘이 되지 않는다.

- **채팅 목록은 지금 보고 있는 상황의 DB에서만 읽는다.** [제안] 2026.12.29 다섯 DB의 목록을 합치지 않는다. 홈은 상황을 고르지 않으므로 `posong_demo_offset`의 목록이다. `conversation_id`는 DB마다 겹칠 수 있어 화면과 API는 늘 상황 이름과 함께 쓴다([배포](deployment.md) 5절).
- 대외비가 들었는지는 이 대화의 `investigations` 가운데 `contains_confidential`이 `true`인 줄이 있는지로 안다.
- **조사 업무(`experiment_id`가 있는 줄)는 대외비가 들어도 목록에서 가리지 않는다.** [제안] 2026.12.29 여러 사람이 함께 쓰는 줄이라, 통째로 가리면 마케팅팀장이 알림이 뜬 조사를 볼 수 없다. 대신 `confidential_docs`에 보는 사람이 볼 수 없는 문서가 든 질문과 답만 가린다([보안](../common/security.md) 1절). 가린 질문과 답은 API가 화면에 내보내지 않고, 그 사람이 이어서 물을 때 AI에게 주는 앞 대화에도 넣지 않는다. 다른 대화는 보안 1절대로 통째로 가린다.

**`experiment_version_promotions`** [확정] 2026.12.28 `version_id`, `promotion_id` 두 칸이다. 둘 다 `bigint`이고 둘이 기본 키다. 할인율은 상품마다 달라 `experiment_products`에 둔다(3-1절).

**`experiment_plan_drafts`** [제안] AI의 제안과 마케터가 정한 값을 나눈다(P-57). 마케터가 정한 값은 지금처럼 `experiment_versions`와 `experiment_products`에 둔다.

| 칸 | 형식 | 비워도 되나 | 조건 |
|---|---|---|---|
| `experiment_id`, `draft_no` | `bigint`, `integer` | 아니요 | 둘이 기본 키. `draft_no`는 1부터 |
| `request_text` | `text` | 예 | 마케터의 수정 요청. 첫 제안은 `null` |
| `hypothesis` | `text` | 예 | |
| `min_lift_amount` | `bigint` | 예 | 원. 0보다 크다. 계산할 자료가 없으면 `null` |
| `min_lift_reason` | `text` | 예 | 금액과 함께 비거나 함께 찬다. |
| `comparison_products` | `jsonb` | 아니요 | `{product_code, reason}[]`. 없으면 `[]` |
| `explanation` | `text` | 예 | 고객이 모자란지 등의 설명 |
| `changes` | `jsonb` | 예 | AI가 고친 항목의 목록 `{field, before, after}[]`. 첫 제안은 `null`이고, 고친 것이 없으면 `[]` |
| `created_at` | `timestamptz` | 아니요 | |

- **`changes`에는 AI가 고친 항목만 넣는다.** [제안] 2026.12.29 `field`는 `hypothesis`, `min_lift_amount`, `comparison_products` 가운데 하나다. `before`는 AI가 본 값, `after`는 AI가 고친 값이다. 비교 상품은 두 값 모두 `product_code`의 목록이고, 고른 이유는 `comparison_products` 칸에서 읽는다. 가설과 최소 증가액은 설정안에 넣을 때 API가 `before`와 지금 값을 비교해, 다르면 마케터가 직접 고친 것으로 보고 그대로 둔다([API](api.md) 4절). 비교 상품은 목록 전체를 비교하지 않는다. `before`와 `after`의 차이에서 AI가 뺀 상품과 더한 상품만 골라 지금 목록에 반영한다. 마케터가 그동안 직접 더하거나 뺀 다른 상품은 그대로 둔다.

**`record_drafts`** [제안] 칸의 이름은 `promotion_records`와 같게 둔다.

| 칸 | 형식 | 비워도 되나 | 조건 |
|---|---|---|---|
| `experiment_id` | `bigint` | 아니요 | 기본 키 |
| `metrics` | `jsonb` | 아니요 | 작성할 때 고정한 숫자(P-63) |
| `funnel` | `jsonb` | 예 | 그룹마다 유입 경로별 고객 수와 상품마다 상세 조회 고객 수. 작성할 때 `customer_events`에서 세어 넣는다. 그 기록은 3개월 뒤 지워지기 때문이다([기록 초안](../evaluation/record-draft.md) 1절). [제안] 2026.12.31 |
| `summary` | `text` | 예 | 줄어든 상품과 이유. AI가 쓴다. |
| `ai_recommendation` | `text` | 아니요 | `expand`, `keep`, `hold`. 규칙 코드가 정한다. |
| `ai_reason`, `followup_checks` | `text` | 예 | |
| `empty_reasons` | `jsonb` | 아니요 | `{항목: 이유}`. 채우지 못한 항목이 없으면 `{}` (R-F07-1) |
| `as_of_at`, `created_at` | `timestamptz` | 아니요 | |

- 마케터가 처음 [저장]을 누르면 API가 초안을 `promotion_records`에 `ai_draft`로 옮기고 고친 글을 넣는다. **이때 API가 기록 번호 `record_code`를 만든다.** 캠페인 코드의 `CMP`를 `REC`로 바꾼 값이다. [예시] `CMP-2027-WK` → `REC-2027-WK`. 이 칸은 비울 수 없고 기본값도 없어, 만들지 않으면 DB가 저장을 거절한다(2026.12.31 시연 덤프로 확인). 캠페인 하나에 실험이 하나라 겹치지 않는다. [제안] 2026.12.31 (issue 74) 그 뒤에는 거기서 고치고, 확인하면 `confirmed`로 바꾼다(2절). `ai_draft`인 동안 숫자는 그대로 두고 글만 고칠 수 있게 하는 트리거가 이미 있다.
- 초안은 한 번만 만들고 바꾸지 않으므로 AI가 처음 쓴 글도 남는다. 두 글이 다르면 화면에 '마케터가 고침'을 표시한다.
- 과거 사례는 `promotion_records`에 있다는 것만으로 찾지 않는다. 최종 결정까지 저장한 기록만 찾는다(D50).

**`removed_products`** [제안] `experiment_id`, `product_id`가 기본 키(`bigint`)이고, `removed_at`(`timestamptz`), `created_by`(`text`), `created_at`(`timestamptz`)을 둔다. 모두 비울 수 없다.

- `decisions.changed_target`에 값을 더하지 않는다. `decision_timeline` 뷰가 가격 오류가 아닌 외부 변경을 모두 '점검을 멈춤'으로 계산하기 때문이다. 품절로 내린 것은 점검을 멈추지 않는다(P-03).

**`substitute_confirmations`** [제안]

| 칸 | 형식 | 비워도 되나 | 조건 |
|---|---|---|---|
| `doc_as_of`, `confirmation_code` | `date`, `text` | 아니요 | 둘이 기본 키. 문서의 기준일과 확인 번호([예시] `SUB-2026-004`) |
| `base_product_id`, `target_product_id` | `bigint` | 아니요 | 기준 상품과 대상 상품. 서로 다르다. |
| `direction` | `text` | 예 | `both`(양방향), `one_way`(단방향). `status`가 `not_substitute`이면 `null`이고, `confirmed`이면 비울 수 없다. 원문에 방향이 "—"로 적혀 있다. |
| `status` | `text` | 아니요 | `confirmed`(확인됨), `not_substitute`(대체 관계 없음 확인) |
| `valid_from`, `valid_to` | `date` | 예 | 적용 범위. 원문은 `2026 FW 시즌 (2026.09 ~ 2027.02)`처럼 달까지만 적혀 있어, 시작 달의 첫날(`2026-09-01`)과 끝 달의 마지막 날(`2027-02-28`)을 넣는다. 최신판(기준일 2026.12.24)의 22줄이 모두 이 모양이다. 달이 없이 시즌만 적힌 줄은 비워 둔다. |
| `confirmed_on` | `date` | 아니요 | 확인한 날 |

**`document_chunks`** [제안] 검색 기술은 대화와 A/B 설계 담당이 바꿀 수 있고, 바꾸면 이 표도 고친다.

| 칸 | 형식 | 비워도 되나 | 조건 |
|---|---|---|---|
| `row_key`, `chunk_no` | `text`, `integer` | 아니요 | 둘이 기본 키. `row_key`는 조항 이름표([예시] `POL-PROMO/v1.4/8/2`). 긴 표는 한 조항이 여러 조각이 된다. |
| `doc_code`, `doc_name`, `clause`, `version` | `text` | 아니요 | 볼 수 있는 문서는 `doc_code`와 직무를 비교해 거른다. |
| `effective_date` | `date` | 아니요 | 기준 날짜에 시행 중인 판을 고른다. |
| `security_level` | `text` | 아니요 | `일반`, `대외비` |
| `search_text` | `text` | 아니요 | 찾을 때 쓰는 조각의 글 |
| `content` | `text` | 아니요 | 답할 때 읽는 조의 글 |
| `embedding` | `vector(1024)` | 아니요 | pgvector 확장이 필요하다. 길이는 arctic-ko의 1,024다([T09](../common/tech-stack.md)). 임베딩 모델을 바꾸면 함께 고친다. |

**`users`** [제안]

| 칸 | 형식 | 비워도 되나 | 조건 |
|---|---|---|---|
| `user_id` | `text` | 아니요 | 기본 키. `asked_by`, `created_by`에 넣는 값 |
| `email` | `text` | 아니요 | 로그인할 때 넣는 이메일. 소문자로 저장하고 같은 값을 막는다(`UNIQUE`). [제안] 2026.12.29 |
| `name` | `text` | 아니요 | 화면에 보일 이름. 시연 계정에는 실제 사람의 이름과 이메일을 쓰지 않는다. [제안] 2026.12.29 |
| `role` | `text` | 아니요 | `promo_marketer`, `next_promo_owner`, `marketing_lead`(계약 4의 `asker_role`) |
| `password_hash` | `text` | 아니요 | 비밀번호를 그대로 저장하지 않는다. |

- **로그인할 때는 `posong_demo_offset`의 `users`만 읽는다.** [제안] 2026.12.29 상황을 바꿔도 다시 로그인하지 않는다. 다른 상황의 DB에 저장하는 `asked_by`와 `created_by`에도 이 `user_id`를 넣는다([배포](deployment.md) 5절).

## 4. 고치지 않는 기록

- 앞선 점검, 판단, 결정은 지우지 않고 추가한다.
- DB가 이미 막는 것(2026.12.28 덤프로 확인): 승인된 판은 승인 취소만 된다(`versions_freeze`). 기록은 확인 전에 글만 고칠 수 있고 숫자와 집계 시각은 고칠 수 없다(`records_freeze`). 확인이 끝난 기록은 바꿀 수 없다.
- 최종 결정은 이유가 있어야 저장된다.
- AI의 제안과 마케터의 결정을 나눠 저장한다.
- 새 테이블 가운데 '추가만'인 것에는 이미 있는 `forbid_change()` 트리거를 건다. [제안]

## 5. 중복과 삭제

- 3개월이 지난 고객별 기록을 지우는 함수 `purge_expired()`와 한 고객의 기록을 지우는 `purge_customer()`가 이미 있다. `purge_expired()`는 점검 worker가 부른다([시스템 구성](../common/system-architecture.md) 2절). `purge_customer()`는 화면을 만들지 않고 운영자가 DB에서 직접 부른다. [제안]
- 새로 만드는 테이블에 고객별 기록이 있으면 이 함수가 지우지 못한다. 새 테이블에는 고객 번호를 두지 않는다. [제안]
- 같은 주문이나 행동이 두 번 들어와도 한 번만 센다(N-02).
- 고객별 기록을 3개월 뒤 지워도 합계와 결정은 남는다(N-15).

## 6. 확인하는 방법

- [ ] 설계 문서마다 끝의 '저장할 것'을 하나씩 짚었을 때, 3절에 줄이 있거나 이미 있는 테이블로 된다고 적혀 있다.
- [ ] 새 테이블마다 카드와 쓰는 쪽이 하나씩 있다.

## 아직 정하지 않은 것

- [x] queue 라이브러리 → Procrastinate 3.12.0. `job_id`는 `bigint`, `queued_at`은 `procrastinate_events`(3-2절), 꺼진 worker의 작업은 다시 실행하지 않고 닫는다([조사 순서](../investigation/flow.md) 6절).
- [x] 임베딩의 길이와 「대체 상품 확인 기록」 최신판의 모양 → 3-2절
