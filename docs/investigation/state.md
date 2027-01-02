# 조사하는 동안 기억할 값 (State)

쓰는 사람 **조사 흐름** · 이름 [결정 필요] · 상태 초안 · 기준 문서 [기획서](../planning/01_프로젝트_기획서.md) · [업무분담표](../업무분담표.md) 2-1절

**이 문서가 답할 질문:** 조사 에이전트는 무엇을 기억하고, 무엇을 저장하고, 무엇을 다음 날로 넘기는가?

**이 문서를 보고 이어 쓰는 사람:** 대화와 A/B 설계(저장된 조사를 읽음), 실험과 검증(채점할 값), AI(Operis DB)

**관련:** 기획서 5-1 · D41, D42 · P-73 · R-F06-8 · N-04

## 0. 쓰기 전에

**읽을 것:** [조사 순서](flow.md) 2절 → [Operis DB](../infra-api/operis-database.md) 1절

- **이 문서에서는 2, 3절을 가장 먼저 쓴다(계약 3).** [ai-client](ai-client.md) 1절(계약 2)을 쓴 다음이다. 다른 팀원이 이 값을 보고 이어 쓴다. 1절은 그다음이다.
- State는 조사가 도는 동안의 기억이고, 저장은 끝난 뒤 DB에 남기는 것이다. 둘을 나눠 적는다.
- 고객별 기록은 State에 넣지 않는다. AI에는 합계만 보낸다(P-72).

## 1. State

- **형식:** 글자, 숫자, 날짜, 목록 가운데 하나. 목록이면 한 칸에 무엇이 들어가는지 2절에 적는다.
- **바뀌는 방법:** '덮어쓰기'는 새 값만 남고, '이어 붙이기'는 앞의 값도 남는다. LangGraph에서 따로 정해야 하는 값이다.

| 이름 | 뜻 | 형식 | 채우는 단계 | 바뀌는 방법 | 다음 조사로 넘기나 |
|---|---|---|---|---|---|
| `experiment_id`, `investigation_id`, `run_id` | 어느 실험, 어느 조사, 어느 실행인지 | 숫자 | 1. 시작 자료 읽기 | 바뀌지 않음 | 넘기지 않음 |
| `as_of` | 기준 시각. 점검한 날(`target_date`)의 다음 날 오전 7시다. 도구를 부를 때마다 넘긴다. | 날짜 | 1. 시작 자료 읽기 | 바뀌지 않음 | 넘기지 않음 |
| `starts_at`, `ends_at` | 실험 시작일과 끝 시각. 시작일은 쌓인 조회 수를 물을 때, 끝 시각은 행사 마지막 날의 조사인지 가릴 때 쓴다([조사 순서](flow.md) 5절). [제안] 2026.12.31 | 날짜 | 1. 시작 자료 읽기 | 바뀌지 않음 | 넘기지 않음 |
| `check` | 점검 결과. 날짜, 표시, 이어진 날수, 뺀 날짜, 하루 차이, 쌓인 차이와 신뢰구간 | `daily_checks` 한 줄과 `daily_check_metrics`의 줄 | 1. 시작 자료 읽기 | 바뀌지 않음 | 넘기지 않음 |
| `request_text` | 마케터가 부탁한 말. 점검이 시작했으면 `null` | 글자 | 1. 시작 자료 읽기 | 바뀌지 않음 | 넘기지 않음 |
| `open_questions` | 남은 의문. [예시] "1.25 13:00~16:30의 유입을 모름" | 목록 | 1. 앞 조사의 것을 읽음, 9. 결과 쓰기에서 새로 씀 | 덮어쓰기 | 넘김(`investigations.carryover`) |
| `hypotheses` | 원인 후보와 상태(남김, 제외, 미확인) | 목록(2절 '원인 후보 한 개') | 2, 5·6, 7, 8 | 덮어쓰기 | 넘기지 않음 |
| `queries` | 조회한 목록. 도구, 조건, 이유, **도구가 돌려준 값 그대로** | 목록(2절 '조회 한 번') | 1, 4(답변 검사가 시킨 다시 조회도 여기서 한다), 9(대안 상품, 결제액 나누기, 과거 사례) | 이어 붙이기 | 넘기지 않음 |
| `next_query` | 다음에 볼 자료와 이유 | `{name, params, reason}`(계약 2의 `tool_call`) | 3. 볼 자료와 이유 고르기, 8. 반대 근거 찾기 | 덮어쓰기 | 넘기지 않음 |
| `missing_checks` | 품절, 가격 변경, 다른 행사, 홈 배너 조회 가운데 아직 안 본 것과, 네 후보 가운데 근거를 채울 조회가 없는 것 | 목록(후보 번호) | 7. 빠뜨린 것 확인하기, 멈추기 전의 근거 확인(코드) | 덮어쓰기 | 넘기지 않음 |
| `wants_stop` | AI가 멈추자고 했는지 | `true`, `false` | 5·6 | 덮어쓰기 | 넘기지 않음 |
| `return_to` | 조회한 뒤 돌아갈 단계. 반대 근거를 찾으려고 조회하면 `8`, 답변 검사가 다시 조회를 시켰으면 `10`이다. 돌아온 단계가 `null`로 되돌린다. 평소에는 `null`이고 5·6번으로 간다. | 숫자(단계 번호) | 8. 반대 근거 찾기, 10. 답변 검사와 저장 | 덮어쓰기 | 넘기지 않음 |
| `counter_returns` | 반대 근거가 나와 5번으로 돌아간 횟수. `1`이면 다시 돌아가지 않는다. | 숫자. 처음에는 `0` | 8. 반대 근거 찾기 | 덮어쓰기 | 넘기지 않음 |
| `mistake_counts` | 이어서 한 실수의 횟수. 하나라도 `2`가 되면 멈춘다. 그 실수를 하지 않고 지나가면 `0`으로 되돌린다. | `{unknown_tool, repeated_query, missing_basis, missed_check}`. 차례로 없는 도구를 고름, 이미 본 조회를 고름, 상태나 근거가 빠짐, 꼭 볼 것을 빠뜨림. 모두 숫자이고 처음에는 `0` | 3, 5·6, 7(코드가 셈) | 덮어쓰기 | 넘기지 않음 |
| `stop_reason` | 멈춘 이유. 계속 조사하면 `null` | 글자(3절의 네 값) | 5·6, 코드(횟수를 다 썼거나 실패했을 때) | 덮어쓰기 | 넘기지 않음 |
| `sentences` | 관측, 추정, 미확인, 대응 방향의 문장 | 목록(계약 4의 `{text, kind, refs, unverified_reason}`) | 9. 결과 쓰기, 10. 답변 검사와 저장 | 덮어쓰기 | 넘기지 않음 |
| `suggested_action` | 고른 대응 방향 | 글자([조사 순서](flow.md) 5절의 네 값) | 9. 결과 쓰기(코드가 고름) | 덮어쓰기 | 넘기지 않음 |
| `check_failures` | 답변 검사에서 걸린 문장, AI가 고른 방법, 고친 결과 | 목록([Operis DB](../infra-api/operis-database.md) `answer_check_failures`) | 10. 답변 검사와 저장 | 덮어쓰기 | 넘기지 않음 |

이름과 형식은 모두 [제안] 2026.12.29이다. `wants_stop`, `return_to`, `counter_returns`, `mistake_counts`는 [제안] 2026.12.31이다.

- **AI를 부를 때는 `queries`의 결과를 줄이지 않고 모두 넣는다.** 숫자, 판정, `gaps`가 요약하다가 사라지지 않게 하려는 것이다. 돌려 봐서 너무 길면 앞의 조회만 요약하는 방법으로 바꾼다. 토큰 수는 아직 재지 않았다.
- **많이 줄어든 상품은 1번에서 코드가 '상품별 결제액' 도구로 조회한다.** 비행사 상품과 비교 상품을 한 번씩, 모두 두 번이다. `queries`에 넣어야 답의 근거(`refs`)로 가리킬 수 있다. 조회 횟수 12번에도 넣는다.
- **조회 횟수는 따로 두지 않는다.** `queries`의 줄 수에서 대안 상품(`alternative_products`) 줄을 뺀 것이 쓴 횟수다([조사 순서](flow.md) 4절). 두 곳에 적으면 어긋날 수 있다.
- **`open_questions`는 저장할 때 한 줄에 하나씩 이어 적는다.** `carryover`가 글(`text`) 칸이기 때문이다.
- **`expected`는 처음 적은 글을 지킨다.** 5·6번에서 AI가 후보 목록을 새로 돌려줘도, 이미 있던 후보의 `expected`는 코드가 처음 값으로 되돌린다. 자료를 본 뒤 예상을 바꾸지 못하게 하려는 것이다. 8번이 쓴 `counter_evidence`도 똑같이 지킨다.
- **`check_failures`는 고칠 때마다 목록을 통째로 다시 쓴다.** [제안] 2026.12.31 고른 방법을 먼저 적고, 다시 조회한 뒤 고친 문장을 채우기 때문이다. 3번이 여기서 `requery`를 고른 문장을 읽는다. DB에는 다 고친 뒤 한 번에 넣는다.

'넘김'으로 적은 값은 앞 조사가 저장한 곳에서 다시 읽는다. LangGraph의 기억에만 두면 다음 날 사라질 수 있다.

## 2. 목록에 들어가는 한 칸의 모양

계약 3 · v10 · 2026.12.31 · 3절에 한 트랜잭션으로 저장하고 이미 닫힌 줄에는 저장하지 않는 규칙 추가(issue 74). 칸은 바뀌지 않음

계약 3 · v9 · 2026.12.31 · 첫 버전의 조사에서 쓰지 않는 `low_stock`을 `issue_type`에서 뺌(issue 74). 칸은 바뀌지 않음

계약 3 · v8 · 2026.12.31 · 3절에 부탁한 말과 사람(`question_text`, `asked_by`), 실험과 점검(`experiment_id`, `check_id`)을 저장하는 곳 추가. 이미 있는 칸이고, 바뀌거나 빠진 칸은 없음

계약 3 · v7 · 2026.12.29 · 3절에 대안 상품을 저장하는 곳 추가. 이미 있는 테이블이고, 바뀌거나 빠진 칸은 없음

계약 3 · v6 · 2026.12.29 · `price_error`의 기준을 프로모션의 기간에 맞추고, 정해진 할인은 `confirmed_issues`에 넣지 않게 함. 칸은 바뀌지 않음

계약 3 · v5 · 2026.12.29 · 3절 `sentences`의 문장에 계약 4 v2의 `unverified_reason` 추가. 바뀌거나 빠진 칸은 없음

계약 3 · v4 · 2026.12.29 · `price_error`를 행사 상품에만 쓰도록 기준을 고침

계약 3 · v3 · 2026.12.29 · `issue_type`에 `price_change`, `unverified_reason`에 `stopped_early` 추가, `price_error`와 `price_change`를 가르는 기준과 조회 기간을 저장하는 시각을 적음

계약 3 · v2 · 2026.12.29 · 3절에 `sentences`와 `not_checked`인 조사를 저장하는 규칙, 글 칸을 만드는 방법, 같은 `job_id`의 줄이 여럿일 때 읽는 방법 추가

계약 3 · v1 · 2026.12.29 · 필드 이름과 타입, 반대 근거와 확인된 문제의 모양, `unverified_reason`, `kind`, `job_id`, `conversation_id` 추가

**2, 3절이 계약 3이다.** 표와 규칙은 네 명이 함께 정했다. [확정] 2026.12.29 바꾸는 규칙은 [업무 연결과 계약](../업무_연결과_계약.md) 5절을 따른다.

- **키는 늘 모두 둔다.** `null`은 모르거나 해당 없음, `[]`는 없음, `0`은 실제 0이다.
- 상품은 `PRD-00163` 같은 `product_code`로 적고, 저장할 때 코드가 DB의 `product_id`로 바꾼다. 시각은 ISO 8601 `+09:00`으로 적는다.
- **`refs`는 조회 결과의 한 줄을 가리킨다.** `[{query_no, row_key}]`이고, `query_no`는 `investigation_queries.seq_no`와 같은 값이다. 이번 조사 안에서만 유일하다. 결과가 0건이면 `row_key`는 `null`이다. 재고처럼 문제가 없어도 상품마다 줄을 주는 도구는 0건이 아니므로 그 상품 줄을 적는다.

**원인 후보 한 개**

| 칸 | 필드 | 타입 | 뜻 | 값이 없을 때 |
|---|---|---|---|---|
| 번호와 이름 | `hypothesis_code`, `label` | string | 같은 후보를 다음 날에도 같은 번호로 부른다. [예시] `exposure_drop` 볼 기회 감소 | 없을 수 없음 |
| 예상 | `expected` | string | 맞다면 보일 것. **자료를 보기 전에** 적는다. [확정] 같이 볼 것 2번 | 없을 수 없음 |
| 상태 | `status` | `kept`, `excluded`, `unverified` | **A그룹만 줄어든 이유로 볼 수 있는지.** 남김, 제외, 미확인 | 없을 수 없음 |
| 미확인인 이유 | `unverified_reason` | `query_failed`, `missing`, `low_count`, `permission_denied`, `query_limit`, `stopped_early` | 조회 실패, 기록이 빠짐, 고객 수 적음, 권한 없음, 횟수를 다 씀, 조사가 일찍 멈춤([조사 순서](flow.md) 4절). 앞의 넷은 [도구](../tools/tools.md) 1절의 상태와 같다. `stopped_early`는 [제안] 2026.12.29이다. | `status`가 `unverified`가 아니거나 볼 수 있는 도구가 없는 후보면 `null` |
| 근거 | `evidence` | `{refs, note}` | 가리키는 줄과 한 문장 | `refs`는 `[]` |
| 반대 근거 | `counter_evidence` | `{result, refs, note}` | 예상과 다른 것. `result`는 `found`(찾음), `not_found`(찾아보았는데 없음), `not_checked`(찾지 않음) | `result`는 `not_checked` |
| 확인된 문제 | `confirmed_issues` | `{issue_type, product_code, refs}[]` | 실제로 있었지만 두 그룹이 똑같이 겪은 일. 화면에는 '확인된 문제'로 보인다. | `[]` |

- `issue_type`은 `stockout`(품절), `price_error`(가격 오류), `price_change`(정상적인 가격 변경), `other_promo`(다른 행사) 가운데 하나다. `price_change`는 [제안] 2026.12.29이다. **`stockout`과 `price_error`만 [대안 상품](../tools/alternative-products.md)으로 넘긴다.**
- **재고가 적은 것은 `confirmed_issues`에 넣지 않는다.** [제안] 2026.12.31 (issue 74) 몇 개부터 적은지 기획서에 기준이 없어, AI가 그때마다 다르게 정할 수 있기 때문이다. 조사에서는 남은 수량만 관측으로 보여 준다. 대안 상품은 마케터가 물으면 대화 에이전트가 찾는다.
- **`price_error`와 `price_change`는 코드가 가른다.** [제안] 2026.12.29 **행사 상품의 할인율이 바뀐 기록에서** 가격 변경 도구의 `is_planned`가 `false`면 `price_error`다([도구](../tools/tools.md) 3-4절). 승인한 할인율로, 그 상품이 든 프로모션의 기간대로 시작하거나 끝나지 않았다는 뜻이다. 실험 기간과는 비교하지 않는다. 프로모션이 캠페인보다 짧으면 정상적으로 끝난 할인도 가격 오류가 되기 때문이다. `is_planned`가 `true`인 정해진 할인은 문제가 아니므로 `confirmed_issues`에 넣지 않는다. 할인 전 가격이 바뀐 것과 비행사 상품의 할인율이 바뀐 것은 `price_change`다. 비행사 상품에는 승인할 때 정한 할인율이 없을 수 있어 비교할 값이 없다. 행사 상품의 할인율을 일부러 바꾸면 그날부터 점검이 멈추므로(P-05), 조사에서 보이는 다른 할인율은 실수일 가능성이 크다. 할인 전 가격이나 비행사 상품의 할인율을 잘못 입력한 것은 도구로 알 수 없어 `price_change`로 남는다.

**조회 한 번**

| 칸 | 필드 (`investigation_queries`의 칸) | 타입 | 뜻 | 값이 없을 때 |
|---|---|---|---|---|
| 순서 | `seq_no` | integer | 몇 번째 조회인지. 조회 번호와 같다. | 없을 수 없음 |
| 도구와 조건 | `source`, `params` | string, object | [도구](../tools/tools.md) 2절의 이름과 조건. 도구가 조회하지 못했으면 잘못 넣은 값을 비우고 저장한다. 고객 번호가 있을 수 있어서다(P-72). [제안] 2027.01.02 | 조건이 없으면 `{}` |
| 조회 기간 | `period_from`, `period_to` | datetime | 조건에 넣은 기간. 도구는 날짜로 받고 끝일도 넣어 센다. 저장할 때는 시작일 0시와 **끝일 다음 날 0시**를 넣고, 끝 시각은 기간에 들어가지 않는다. [예시] 1.21~1.27은 `2027-01-21T00:00:00+09:00`, `2027-01-28T00:00:00+09:00`. `experiment_versions.ends_at`과 같은 방법이다. `params`에는 도구에 넣은 날짜를 그대로 둔다. [제안] 2026.12.29 | 기간이 없는 도구는 `null` |
| 고른 이유 | `selection_reason` | string | 왜 이 자료를 골랐는지 | 빈 문자열도 오류 |
| 결과 | `result` | 계약 1 전체 | 도구가 돌려준 값 그대로. 답변 검사가 이 값과 숫자를 비교한다. | 없을 수 없음 |
| 조회 시각 | `queried_at` | datetime | **시연 속 시각.** DB의 `experiment.clock()`이 주는 값이다. 실제로 걸린 시간은 [실행 기록](../evaluation/run-log.md)에서 잰다. | 없을 수 없음 |

**[예시]** 원인 후보 한 개

```json
{
  "hypothesis_code": "exposure_drop",
  "label": "볼 기회 감소",
  "expected": "A에서만 홈 배너 유입이 줄었을 것",
  "status": "kept",
  "unverified_reason": null,
  "evidence": {
    "refs": [
      {"query_no": 2, "row_key": "home_banner"},
      {"query_no": 2, "row_key": "PRD-00163"}
    ],
    "note": "홈 배너 유입 A 0.021, B 0.213"
  },
  "counter_evidence": {
    "result": "not_found",
    "refs": [{"query_no": 2, "row_key": "home_banner"}],
    "note": "조회가 두 그룹에서 비슷하다는 결과는 없었다."
  },
  "confirmed_issues": []
}
```

'볼 기회 감소'를 남길 때는 합친 줄과 줄어든 상품 줄을 `evidence.refs`에 모두 넣는다([조사 순서](flow.md) 3절). 위에는 상품을 하나만 적었다.

**1월 25일의 State** '자기잠식 의심' 데이터로 적었다. 길어지지 않게 일부 칸만 보인다. 26일 조사는 `open_questions`만 넘겨받고 나머지는 새로 읽는다([조사 순서](flow.md) 7절).

```json
{
  "starts_at": "2027-01-21T00:00:00+09:00",
  "as_of": "2027-01-26T07:00:00+09:00",
  "check": {
    "target_date": "2027-01-25",
    "status": "watch"
  },
  "hypotheses": [
    {
      "hypothesis_code": "exposure_drop",
      "status": "unverified",
      "unverified_reason": "missing"
    },
    {
      "hypothesis_code": "stockout",
      "status": "excluded"
    },
    {
      "hypothesis_code": "price_change",
      "status": "excluded"
    },
    {
      "hypothesis_code": "other_promo",
      "status": "excluded"
    }
  ],
  "stop_reason": "no_more_data",
  "suggested_action": "request_check",
  "open_questions": [
    "1.25 13:00~16:30의 유입을 모름"
  ]
}
```

## 3. 끝난 뒤 저장할 것

이미 있는 칸을 먼저 쓴다. 칸이 없을 때만 새로 부탁한다. 따로 적지 않은 칸은 `investigations`에 있다. '모자란 것'은 [Operis DB](../infra-api/operis-database.md) 3절에 부탁한다.

| 저장할 것 | 칸 | 값이 없을 때 | 모자란 것 |
|---|---|---|---|
| 기록 종류 | `kind`: `investigation`(조사), `chat_answer`(질문에 답한 기록) | 없을 수 없음 | **새 칸** |
| 작업 번호 | `job_id`. queue가 만든 번호를 AI worker가 적는다. | queue를 거치지 않았으면 `null` | **새 칸** |
| 부탁한 대화 | `conversation_id`. [조사 맡기기](../chat/chat-agent.md) 7절에서 받은 값 | 점검이 시작한 조사는 `null` | **새 칸** |
| 부탁한 말과 사람 | `question_text`, `asked_by`. 계약 6의 `request_text`와 `requested_by`다. DB는 `question_text`가 있으면 `asked_by`도 있어야 받는다. [제안] 2026.12.31 | 점검이 시작한 조사는 둘 다 `null` | 없음 |
| 실험과 점검 | `experiment_id`, `check_id`. 계약 6의 `experiment_id`와, `target_date`로 찾은 점검의 번호다. [제안] 2026.12.31 | 조사는 없을 수 없음 | 없음 |
| 앞선 조사와의 연결 | `prev_investigation_id` | 첫 조사는 `null` | 없음 |
| 관측, 추정, 미확인 | `observed`, `inferred`, `unverified` (string) | `null` | 없음 |
| 문장마다 붙은 근거 | `sentences`: 계약 4의 `{text, kind, refs, unverified_reason}[]`. [답변 검사](../tools/answer-check.md)를 통과한 문장만 넣는다. 조사와 질문의 답에 모두 쓴다. [제안] | 끝나지 않았거나 실패했으면 `null` | **새 칸** |
| 대응 방향 | `suggested_action`([조사 순서](flow.md) 5절의 네 가지), `suggested_action_text` | `null` | 없음 |
| 멈춘 이유 | `stop_reason`: `explained`, `no_more_data`, `query_limit`, `failed` | 진행 중이면 `null` | 없음 |
| 끝난 시각 | `finished_at` | 진행 중이면 `null` | 없음 |
| 남은 의문 | `carryover`. 한 줄에 하나씩 적는다. [제안] 2027.01.02 | `null` | 없음 |
| 원인 후보 | `investigation_hypotheses`의 `hypothesis_code`, `label`, `status`, `evidence` | 2절 | **새 칸** `expected`, `counter_evidence`, `confirmed_issues`, `unverified_reason`. `evidence`는 text라 `jsonb`로 바꾼다. |
| 조회 | `investigation_queries` | 2절 | 없음. 도구가 걸린 시간(`duration_ms`)은 [실행 기록](../evaluation/run-log.md)이 부탁한다. |
| 대안 상품 | `alternative_candidates`. 후보와 뺀 상품을 한 줄씩. 칸은 [대안 상품](../tools/alternative-products.md)의 '저장할 것'에 있다. [제안] | 줄이 없음. 찾아보지 않은 것인지, 맞는 상품이 없는 것인지는 `investigation_queries`로 가른다. | 없음 |
| 대외비를 인용했는지 | `contains_confidential`, `confidential_docs` | `false`, 빈 목록 | 없음 |

**저장하는 때**

- **시작할 때** 조사 한 줄을 만든다. `finished_at`과 `stop_reason`은 둘 다 `null`이고, 읽는 쪽은 이것을 '진행 중'으로 본다.
- **조회할 때마다** `investigation_queries`에 한 줄을 저장한다. 중간에 끊겨도 조회 기록이 남는다.
- **끝나면** 원인 후보, 대안 상품, 결론, `finished_at`, `stop_reason`을 한 트랜잭션으로 저장한다. DB는 `finished_at`과 `stop_reason`이 함께 비거나 함께 차 있어야 저장한다. **`finished_at`이 비어 있는 줄에만 저장한다.** 그사이 `failed`로 닫힌 줄이면 아무것도 저장하지 않고 서버 로그에 한 줄 남긴다. 끊긴 것으로 보고 닫았는데 사실은 돌고 있던 worker가 뒤늦게 결과를 덮어쓰지 못하게 하려는 것이다. [제안] 2026.12.31 (issue 74)
- **조사가 실패해도** `stop_reason`을 `failed`로 두고 `finished_at`을 채운다. 조회 기록은 남기고, 결론은 `null`, 후보는 `[]`로 둔다.
- **답변 검사를 하지 못한 조사도(`not_checked`) `failed`로 저장한다.** [확정] 2026.12.29 저장하는 모양은 위와 같다. 검사받지 않은 원인 후보와 결론은 남기지 않으므로 화면에는 '조사하지 못함'이 보이고, 대화 에이전트도 그 내용을 답에 쓰지 못한다.
- **프로세스가 꺼져 두 칸을 채우지 못한 줄은** AI worker가 `failed`로 닫는다. 이미 끝난 줄은 닫지 않는다. 다시 실행되지 않은 줄과 질문에 답하던 줄도 닫는다. 방법은 [조사 순서](flow.md) 6절에 있다.
- **같은 `job_id`의 줄이 여럿이면 가장 나중에 만든 줄이 그 작업의 결과다.** [제안] 2026.12.29 끊긴 줄을 닫고 새 줄을 넣는 것은 한 트랜잭션에서 한다. 그래서 읽는 쪽은 다시 실행 중인 작업을 '조사하지 못함'으로 보지 않는다.
- **글 칸은 코드가 `sentences`로 만든다.** [제안] 2026.12.29 조사는 `kind`가 같은 문장을 이어 `observed`, `inferred`, `unverified`, `suggested_action_text`에 넣고, 질문의 답은 모든 문장을 차례로 이어 `answer_text`에 넣는다. 글 칸에도 답변 검사를 통과한 문장만 있으므로 어느 쪽을 읽어도 내용이 같다. 코드가 넣는 정해진 안내문은 `sentences`를 `null`로 둔다.

## 끝나는 기준

- [x] [조사 순서](flow.md)의 카드에 나오는 값이 1절에 모두 있다. 1절에만 있고 아무 단계도 쓰지 않는 값은 없다.
- [x] 1월 25일의 State를 실제 값으로 적어 보았고, 26일 조사가 그것만으로 시작할 수 있다.
- [x] 저장할 것마다 칸이 있거나 '모자란 것'에 적혀 있다.

## 아직 정하지 않은 것

없음
