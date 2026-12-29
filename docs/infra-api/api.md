# API

쓰는 쪽 AI · 확인 대화·실험팀 · 상태 목차 · 기준 문서 [기획서](../planning/01_프로젝트_기획서.md) · [업무분담표](../업무분담표.md) 4절

**이 문서가 답할 질문:** 화면, 쇼핑몰, 서비스가 무엇을 주고받는가?

**관련:** F01~F08 · R-F03-4, R-F04-8 · N-02, N-05~N-07

## 0. 쓰기 전에

**읽을 것:** [화면](../data-dashboard/screens.md) 1절 → 화면설계서의 해당 절 → 이 문서 3절의 기능별 설계 문서

**이미 정한 것. 다시 정하지 않는다.**

- 화면과 서버는 REST, AI의 진행 상황은 SSE로 주고받는다. [확정]
- API는 AI를 부르지 않는다. queue에 넣기만 한다. [확정]
- 고객 배정은 API가 한다. [확정] 2026.12.25

## 1. 모든 API가 지킬 것

| 정할 것 | 값 |
|---|---|
| 주소를 짓는 법 | `/api/` 뒤에 대상을 영어 복수형으로 적는다. [예시] `GET /api/campaigns/CMP-2027-WK/metrics`. 상품과 행사는 내부 번호가 아니라 업무 코드로 적는다. **실험도 번호 대신 캠페인 코드로 찾는다.** 캠페인 하나에 실험이 하나이기 때문이다([등록](registration.md) 1절). [제안] 2026.12.29 |
| 시각 | 한국 시간이고 시간대를 붙인다(ISO 8601). [예시] `2027-01-28T09:00:00+09:00`. 날짜만 필요하면 `2027-01-28`로 쓴다. 도구, State, 실행 기록과 같다. [제안] 2026.12.29 |
| 금액과 비율 | 금액은 서버가 원 단위로 반올림한 숫자다. 쉼표와 '원'은 화면이 붙인다. 할인율과 배정 비율은 DB와 같은 만분율이고 이름이 `_bps`로 끝난다. 15%는 `1500`이다. **'늘었다', '줄었다'는 서버가 반올림하기 전 값으로 정해 함께 보낸다.** 화면이 숫자를 보고 다시 정하지 않는다. [제안] 2026.12.29 |
| 값이 없을 때 | 0과 누락을 나눈다. 값은 비우고 상태를 함께 준다. 상태 이름은 [도구](../tools/tools.md) 1절과 같다. |
| 기준 시각 | 화면에서 고른 날짜(1.28 / 2.4)를 요청에 담는다. 담지 않으면 `experiment.demo_as_of()`를 쓴다([회사 DB](../common/company-db.md) 3절). [제안] 메뉴마다 다른 날짜를 볼 수 있어야 하기 때문이다(화면설계서 3.4). 답에 집계 시각을 넣는다. |
| 시연 데이터 | 화면에서 고른 상황을 요청에 담는다. 담지 않으면 '자기잠식 의심'이다. [확정] 2026.12.28 담는 자리와 이름은 아래 '상황과 날짜를 담는 방법'에 있다. |
| 누가 했는지 | 승인, 판단, 결정은 로그인한 사람과 기준 시각을 남긴다(N-05). 화면이 보낸 이름을 믿지 않는다. |
| 권한 | **보기와 AI에게 묻기는 세 직무 모두 하고, 저장하는 것은 프로모션 마케터만 한다.** 아래 '할 수 있는 직무'에 있다. [제안] 2026.12.29 |

**할 수 있는 직무** [제안] 2026.12.29

| 하는 일 | 할 수 있는 사람 |
|---|---|
| 보기, AI에게 묻기, 내가 볼 수 있는 대화를 '업무 완료'로 표시하기 | 로그인한 세 직무 모두. 볼 수 있는 문서와 대화는 직무마다 다르다([보안](../common/security.md) 1절). |
| 등록, 설정안 고치기와 수정 요청, 승인과 승인 취소, 판단과 상품 문제 저장, 행사 자료 저장, 기록 고치기와 확인, 최종 결정, '복구할 수 없음' 확인 | 프로모션 마케터 |
| 처음으로 되돌리기 | 프로모션 마케터. 모든 상황에서 남긴 것을 지우고 되살릴 수 없다. |
| 회원의 그룹 묻기 | 비밀 키를 가진 쇼핑몰의 서버([고객 배정](assignment.md) 4절) |

- 승인, 운영 중 판단, 최종 결정은 회사 규정과 정책이 프로모션 마케터에게 맡긴 일이다([비즈니스 정책](../planning/04_비즈니스_정책.md) 8절). 다음 행사 담당자는 지난 기록을 찾아 참고하는 사람이다([서비스 범위](../planning/02_서비스_범위.md)).
- 화면이 단추를 끄더라도 API가 한 번 더 막는다. 직무는 로그인 쿠키에서 읽고, 화면이 보낸 직무를 믿지 않는다.

**상황과 날짜를 담는 방법** [제안] 2026.12.29

주소 뒤에 `scenario`와 `date`를 붙인다. [예시] `/api/campaigns/CMP-2027-WK/metrics?scenario=offset&date=2027-01-28`

| `scenario` | 상황 | 연결할 DB |
|---|---|---|
| `offset`(담지 않으면 이 값) | 자기잠식 의심 | `posong_demo_offset` |
| `pre` | 등록 전 | `posong_demo_pre` |
| `wobble` | 잠깐 흔들림 | `posong_demo_wobble` |
| `growth` | 정상 증가 | `posong_demo_growth` |
| `gap` | 자료 부족 | `posong_demo_gap` |

- **조회와 저장 모두 주소에 담는다.** AI의 진행 상황을 받는 연결(SSE)은 주소에만 값을 담을 수 있어, 한 가지 방법으로 맞춘다.
- 표에 없는 이름이면 연결하지 않고 아래의 '넣은 값이 잘못됨'으로 답한다([배포](deployment.md) 5절).
- 쇼핑몰은 둘 다 담지 않는다([고객 배정](assignment.md) 4절).

**오류의 모양** [제안] 2026.12.29

| 상황 | 상태 코드 | 돌려줄 것 |
|---|---|---|
| 넣은 값이 잘못됨 | 422 | 잘못된 칸과 마케터에게 보여줄 말 |
| 로그인하지 않음 | 401 | 화면이 로그인 화면으로 보낸다. |
| 볼 수는 있지만 저장할 수 없는 직무 | 403 | "프로모션 마케터만 할 수 있습니다." [예시] |
| 볼 수 없는 대화나 문서 | 404 | "찾을 수 없습니다." [예시] 없는 것과 똑같이 답한다. 있다는 사실도 드러내지 않기 위해서다([도구](../tools/tools.md) 1절). |
| 규칙 때문에 할 수 없음(기간이 겹쳐 승인 못 함) | 409 | 이유와 할 수 있는 일([등록](registration.md) 3절) |
| 서버 오류 | 500 | "잠시 뒤 다시 시도해 주세요." [예시] 자세한 내용은 기록에만 남긴다. |

오류의 답은 모두 같은 모양이다. `code`는 화면이 가려 쓰는 이름, `message`는 마케터에게 보여줄 말, `fields`는 잘못된 칸의 이름과 이유다. 잘못된 칸이 없으면 `fields`는 `[]`다.

```json
{"code": "period_overlap", "message": "같은 기간에 승인된 실험이 있습니다. 가장 빠른 시작일은 2월 4일입니다.", "fields": []}
```

이 예의 이름과 문장은 [예시]다.

## 2. AI가 필요한 요청 [확정] 2026.12.28

(예전 설계 1.1-2, 1.4-1) 조회, 등록, 승인, 판단 저장은 AI가 필요 없으므로 바로 답한다(예전 설계 1.3-2).

1. 작업을 queue에 넣고 '접수됨'과 작업 번호(`job_id`)를 바로 돌려준다. 처음에는 실행 번호라고 적었지만, 실행 번호(`run_id`)는 AI worker가 일을 시작할 때 생긴다([Operis DB](operis-database.md) 2절). [제안] 2026.12.29
2. 진행 상황은 SSE로 보낸다.
3. 결과가 저장되면 화면이 REST로 가져간다.

마케터가 대화에서 부탁한 조사도 같은 방법으로 진행 상황과 결과를 보여준다(D53). queue에는 API가 아니라 AI worker의 대화 에이전트가 넣는다.

| 정할 것 | 적는 법 |
|---|---|
| 진행 상황에 보낼 말의 종류 | 아래 '진행 상황' [제안] 2026.12.29 |
| 화면을 새로 고쳤을 때 이어 보는 방법 | 화면이 대화를 다시 가져온다. 끝난 답은 저장된 것을 보여준다. 끝나지 않았으면 그 작업 번호로 진행 상황에 다시 연결하고, 다음에 바뀌는 단계부터 보여준다. 지나간 단계는 다시 보내지 않는다. **아직 시작하지 않은 질문은 API가 queue에서 읽어 함께 준다.** 질문은 AI worker가 시작할 때 저장하므로, 그 전에 새로 고치면 쓴 질문이 사라져 보이기 때문이다. [제안] 2026.12.29 |
| 같은 버튼을 두 번 눌렀을 때 | 아래 '같은 단추를 두 번 눌렀을 때' [제안] 2026.12.29 |

**같은 단추를 두 번 눌렀을 때** [제안] 2026.12.29 답이 올 때까지 화면이 단추를 잠그고, 서버도 한 번 더 막는다.

| 하는 일 | 서버가 하는 일 |
|---|---|
| 등록, 승인, 승인 취소, 업무 완료처럼 상태를 바꾸는 것 | 이미 그 상태면 새로 만들지 않고 지금 상태를 돌려준다. 오류가 아니다. |
| 판단, 조건이 바뀜, 상품 문제처럼 이력에 줄을 더하는 것 | 같은 사람이 같은 기준 시각에 같은 내용을 이미 저장했으면 그 줄을 돌려준다. |
| 질문 보내기 | 같은 대화에 같은 글의 질문이 아직 답을 기다리면 새로 넣지 않고 그 작업 번호를 돌려준다. 다른 질문은 그대로 받는다. |
| 설정안 쓰기와 수정 요청, 기록 초안 쓰기 | 같은 실험에 같은 일이 끝나지 않았으면 그 작업 번호를 돌려준다. |
| 다시 조사해 달라고 부탁하기 | API가 아니라 대화 에이전트가 막는다([질의응답](../chat/chat-agent.md) 7절). |

- 질문을 이렇게 막아야 AI worker가 꺼져 [다시 시도]를 여러 번 눌러도, 다시 켜졌을 때 같은 답이 여러 개 나오지 않는다.
- 확인하고 넣는 동안 같은 요청이 끼어들지 않게, 그 대화나 실험의 줄을 잠그고 한 트랜잭션에서 한다.

**진행 상황** [제안] 2026.12.29

| `stage` | 화면에 보일 말 [예시] | 언제 |
|---|---|---|
| `queued` | 기다리는 중 | 작업을 넣고 아직 시작하지 않음 |
| `collecting` | 자료를 보는 중 | 자료를 고르거나 조회함. `source`에 어떤 자료인지 함께 보낸다. [예시] "사내 문서를 보는 중" |
| `writing` | 답을 쓰는 중 | AI가 답, 결론, 설정안, 초안을 씀 |
| `checking` | 숫자와 근거를 확인하고 있습니다 | [답변 검사](../tools/answer-check.md)와 고치기 |
| `done` | - | 결과를 저장함. 화면이 결과를 가져간다. |
| `failed` | [질의응답](../chat/chat-agent.md) 5절의 정해진 말 | 답하지 못한 채로 끝남 |

- **검사를 통과하기 전의 답은 보내지 않는다.** 단계만 알리고, 답은 저장된 뒤 화면이 가져간다.
- **AI worker가 단계가 바뀔 때마다 PostgreSQL의 알림(`NOTIFY`)으로 알리고, API가 받아 화면에 보낸다.** 작업 번호, 단계, 자료 이름만 담는다. 이미 쓰는 DB의 기능이라 서버나 테이블을 더하지 않는다. 상황마다 DB가 다르므로 API는 그 작업이 든 DB의 알림을 듣는다.
- `queued`는 API가 작업을 넣은 뒤 스스로 보낸다. AI worker가 꺼져 있어도 화면은 기다리는 중임을 안다.
- 끊기지 않게 보내는 신호의 간격은 [배포](deployment.md) 1절에 있다.

## 3. API 목록

화면설계서의 항목을 하나씩 옮긴다. **한 화면에 API가 여럿이면 줄을 나눈다.** 주소, 하는 일, 바로와 접수는 모두 [제안] 2026.12.29이다. 주소의 `{code}`는 캠페인 코드다.

| 화면 | 화면설계서 | 하는 일 | 주소 | 바로 / 접수 | 요구사항 | 자세한 규칙 |
|---|---|---|---|---|---|---|
| 로그인 | 4절 | 로그인 | `POST /api/session` | 바로 | N-09 | [보안](../common/security.md) |
| 로그인 | 3.2 | 로그아웃 | `DELETE /api/session` | 바로 | N-09 | [보안](../common/security.md) |
| 로그인 | 3.2 | 지금 로그인한 사람과 직무 보기 | `GET /api/session` | 바로 | N-09 | [보안](../common/security.md) |
| 캠페인 목록과 배너 일정 | 7.1 | 캠페인 카드, 상태별 수, 배너 일정을 한 번에 보기 | `GET /api/campaigns` | 바로 | R-F01-7 | [등록](registration.md) |
| 캠페인 등록 | 7.2 | 고를 캠페인 목록 보기 | `GET /api/campaign-candidates` | 바로 | R-F01-6 | [등록](registration.md) 1절 |
| 캠페인 등록 | 7.2 | 고른 캠페인의 프로모션, 배너, 상품 보기. 체크한 프로모션을 함께 보내면 등록을 막는 이유와 알릴 것도 준다. | `GET /api/campaign-candidates/{code}` | 바로 | R-F01-1~R-F01-6 | [등록](registration.md) 2, 3절 |
| 캠페인 등록 | 7.2 | 저장 | `POST /api/campaigns` | 바로. AI의 설정안 쓰기는 접수 | R-F01-1~R-F01-3, R-F02-1 | [등록](registration.md) 3절 |
| 캠페인 등록 | 7.2 | 승인 전에 프로모션을 더하거나 빼기 | `PUT /api/campaigns/{code}/promotions` | 바로 | R-F01-6 | [등록](registration.md) 4절 |
| 설정안과 승인 | 7.3 | 캠페인 상세의 요약과 등록한 내용 보기 | `GET /api/campaigns/{code}` | 바로 | R-F01-1, R-F01-2 | [등록](registration.md) |
| 설정안과 승인 | 7.3 | 설정안 보기 | `GET /api/campaigns/{code}/plan` | 바로 | R-F02-1~R-F02-3, R-F02-5 | [설정안](../chat/experiment-plan.md) |
| 설정안과 승인 | 7.3, 7.4 | 최소 증가액 고치기, 비교 상품 빼고 더하기 | `PATCH /api/campaigns/{code}/plan` | 바로 | R-F02-2, R-F02-3 | [설정안](../chat/experiment-plan.md) |
| 설정안과 승인 | 7.4 | 비교 상품으로 더할 상품 보기 | `GET /api/campaigns/{code}/plan/products` | 바로 | R-F02-2 | [설정안](../chat/experiment-plan.md) 4절 |
| 설정안과 승인 | 7.4 | 수정 요청 보내기 | `POST /api/campaigns/{code}/plan/revisions` | 접수 | R-F02-4 | [설정안](../chat/experiment-plan.md) 6절 |
| 설정안과 승인 | 7.4 | 승인 | `POST /api/campaigns/{code}/approval` | 바로 | R-F01-4, R-F02-4, R-F02-5 | [등록](registration.md) 3, 4절 |
| 설정안과 승인 | 7.3 | 승인 취소 | `DELETE /api/campaigns/{code}/approval` | 바로 | R-F02-6 | [등록](registration.md) 4절 |
| 모니터링 | 6.1, 6.3, 6.5, 6.7, 6.8 | 화면과 설명 팝업의 숫자, 현재 표시를 한 번에 보기 | `GET /api/campaigns/{code}/metrics` | 바로 | R-F04-1~R-F04-10, R-F05-3, R-F05-7 | [지표](../data-dashboard/metrics.md) |
| 알림과 조사 | 3.2, 6.2, 6.6 | 알림 보기. 종과 메뉴의 알림 수도 이 값을 쓴다. | `GET /api/alerts` | 바로 | R-F05-2, R-F05-4~R-F05-6 | [매일 점검](../data-dashboard/daily-check.md) |
| 알림과 조사 | 10.2, 10.3 | 날짜별 조사 목록 보기 | `GET /api/campaigns/{code}/investigations` | 바로 | R-F05-5, R-F06-8 | [매일 점검](../data-dashboard/daily-check.md) |
| 알림과 조사 | 10.2, 10.3 | 조사 하나 보기. 원인 후보, 대안 상품, 근거를 함께 준다. | `GET /api/campaigns/{code}/investigations/{investigation_id}` | 바로 | R-F06-1, R-F06-5~R-F06-9 | [Operis DB](operis-database.md) 3절 |
| AI 대화 | 3.1 | 채팅 목록 보기. 찾기는 화면이 받은 목록에서 한다. | `GET /api/conversations` | 바로 | N-09 | [Operis DB](operis-database.md) 3절 |
| AI 대화 | 3.3, 5절 | 새로 묻기 | `POST /api/conversations` | 접수 | R-F06-2~R-F06-6 | [질의응답](../chat/chat-agent.md) |
| AI 대화 | 3.3, 10절 | 대화 보기. 답마다 근거와 조회 내역을 함께 준다. | `GET /api/conversations/{conversation_id}` | 바로 | R-F06-5, R-F06-6, N-04, N-09 | [질의응답](../chat/chat-agent.md) |
| AI 대화 | 3.3, 10.1 | 이어 묻기. 다시 조사해 달라는 부탁도 여기로 온다. | `POST /api/conversations/{conversation_id}/questions` | 접수 | R-F06-2, R-F06-11 | [질의응답](../chat/chat-agent.md) |
| AI 대화 | 3.3, 10.1 | 진행 상황 받기 | `GET /api/jobs/{job_id}/events` | 이어서 보냄(SSE) | R-F06-11 | 2절 |
| AI 대화 | 10.1 | 업무 완료로 표시하거나 되돌리기, 마지막으로 본 시각 남기기 | `PATCH /api/conversations/{conversation_id}` | 바로 | R-F06-11 | [Operis DB](operis-database.md) 3절 |
| 판단과 이력 | 7.3 | 이력 보기 | `GET /api/campaigns/{code}/history` | 바로 | R-F08-3, N-05 | [화면](../data-dashboard/screens.md) 3절 |
| 판단과 이력 | 7.4, 10.2 | 판단 기록이나 '조건이 바뀜' 저장 | `POST /api/campaigns/{code}/decisions` | 바로 | R-F08-1, R-F08-4 | [Operis DB](operis-database.md) 4절 |
| 판단과 이력 | - | 상품 문제 저장(가격 입력 오류를 바로잡음, 품절로 내림) | `POST /api/campaigns/{code}/product-issues` | 바로 | R-F02-5, R-F08-4 | [화면](../data-dashboard/screens.md) 3절 |
| 기록 초안과 최종 결정 | 7.3 | 행사 자료 보기 | `GET /api/campaigns/{code}/assets` | 바로 | R-F07-3 | [기록 초안](../evaluation/record-draft.md) 1절 |
| 기록 초안과 최종 결정 | 7.3 | 행사 자료 저장 | `POST /api/campaigns/{code}/assets` | 바로 | R-F07-3 | [기록 초안](../evaluation/record-draft.md) 1절 |
| 기록 초안과 최종 결정 | 8.1 | 기록 목록 보기 | `GET /api/records` | 바로 | R-F07-4 | [기록 초안](../evaluation/record-draft.md) |
| 기록 초안과 최종 결정 | 8.2 | 기록 보기 | `GET /api/campaigns/{code}/record` | 바로 | R-F07-1, R-F07-2, R-F07-5 | [기록 초안](../evaluation/record-draft.md) |
| 기록 초안과 최종 결정 | 8.3 | 까닭 고치기 | `PATCH /api/campaigns/{code}/record` | 바로 | R-F07-4 | [기록 초안](../evaluation/record-draft.md) 3절 |
| 기록 초안과 최종 결정 | 8.3 | 내용 확인 | `POST /api/campaigns/{code}/record/confirmation` | 바로 | R-F07-4 | [기록 초안](../evaluation/record-draft.md) 3절 |
| 기록 초안과 최종 결정 | 8.3 | 최종 결정 저장, 결정 바꾸기 | `POST /api/campaigns/{code}/record/decisions` | 바로 | R-F08-2, R-F08-3 | [기록 초안](../evaluation/record-draft.md) 3절 |
| 기록 초안과 최종 결정 | 8.2, 8.3 | '복구할 수 없음' 확인 | `POST /api/campaigns/{code}/excluded-days` | 바로. AI의 초안 쓰기는 접수 | R-F07-1, R-F07-6 | [기록 초안](../evaluation/record-draft.md) 3절 |
| 지난 기록과 조건 견주기 | 9절 | 목록, 상세, 조건 견주기에 쓸 값을 한 번에 보기 | `GET /api/past-records` | 바로 | R-F06-10, R-F08-5 | [Operis DB](operis-database.md) 2절 |
| 시연 데이터 고르기, 기준 날짜 바꾸기 | 3.4 | API가 없다. 화면이 다른 요청에 상황과 날짜를 담는다(1절). | - | - | N-13, N-14 | [배포](deployment.md) 5절 |
| 처음으로 되돌리기 | 3.4 | 되돌리기 시작 | `POST /api/demo/reset` | 바로. 되돌리는 명령은 따로 돈다. | N-14 | [배포](deployment.md) 5절 |
| 처음으로 되돌리기 | 3.4 | 되돌리는 중인지, 끝났는지, 어디서 멈췄는지 보기 | `GET /api/demo/reset` | 바로 | N-14 | [배포](deployment.md) 5절 |
| 쇼핑몰 홈 | - | 회원의 그룹 묻기 | `POST /api/assignments` | 바로 | R-F03-1, R-F03-2, R-F03-5, R-F03-6 | [고객 배정](assignment.md) 4절 |

- **모니터링의 숫자는 한 번에 보낸다.** [제안] 2026.12.29 카드와 팝업이 따로 받으면 그사이 주문이 들어와 카드마다 집계 시각이 달라지고, 행사 상품과 비행사 상품을 더해도 전체 상품과 맞지 않을 수 있다(R-F04-1).
- **설정안은 고칠 때마다 저장한다.** [제안] 2026.12.29 화면에 저장 단추가 따로 없어, 새로 고쳐도 고친 값이 남아야 한다. 저장한 뒤 다시 계산한 필요한 고객 수와 예상 고객 수를 함께 돌려준다. 최소 증가액은 글자마다 보내지 않고 입력을 멈췄을 때 보낸다.
- **행사 자료는 마케터가 이미지를 올리거나 글을 적어 저장한다.** [제안] 2026.12.29 화면을 자동으로 찍는 프로그램은 만들지 않는다. 이미지는 API가 S3에 넣고 `record_assets`에 한 줄을 더한다. 진행 중에만 저장할 수 있다(화면설계서 7.3).

## 4. API 카드

**저장하거나 AI에게 맡기는 API만 카드로 쓴다.** [제안] 2026.12.29 보기만 하는 API는 '보기만 하는 API' 표에 돌려주는 값과 읽는 곳을 한 줄씩 적는다. 막는 때와 두 번 눌렀을 때를 적을 것이 없기 때문이다.

**보기만 하는 API** [제안] 2026.12.29 로그인한 세 직무가 모두 볼 수 있다. 값이 없을 때와 기준 시각은 1절을 따른다.

| 주소 | 돌려주는 값 | 읽는 곳 |
|---|---|---|
| `GET /api/session` | 이름, 직무. 로그인하지 않았으면 401 | 로그인 쿠키 |
| `GET /api/campaigns` | 캠페인마다 코드, 이름, 기간, 상태, 두 배너 이름, 행사 상품 수, 할인율의 가장 낮은 값과 높은 값, 최소 증가액. 상태별 수. 배너 일정에 그릴 승인한 기간, 초안의 기간, 비어 있는 기간 | `experiments`, `experiment_versions`, `experiment_products`, `experiment_status` |
| `GET /api/campaign-candidates` | 시작 전이고 등록하지 않은 캠페인마다 코드, 이름, 기간, 프로모션 수 | `marketing.campaigns`, `marketing.promotions`, `experiments` |
| `GET /api/campaign-candidates/{code}` | 프로모션마다 이름, 기간, 상품. 상품마다 이름, 분류, 정가, 할인율, 할인가. 두 배너와 연결 페이지. 등록을 막는 이유. 알릴 것(기간 겹침과 가장 빠른 시작일, 출시 60일, 프로모션의 기간) | [등록](registration.md) 1~3절의 테이블 |
| `GET /api/campaigns/{code}` | 이름, 기간, 상태, 구좌, 두 배너와 연결 페이지, 행사 상품과 할인가, 최소 증가액, 진행 단계마다의 날짜. 끝났으면 최종 결정 | `experiments`, `experiment_versions`, `experiment_arms`, `experiment_products`, `decisions` |
| `GET /api/campaigns/{code}/plan` | 가설, 배정, 지표와 판정 기준, 정한 최소 증가액, AI가 제안한 금액과 이유, 필요한 고객 수와 예상 고객 수, 비교 상품과 고른 이유, 뺀 상품. 비어 있는 이유, AI가 고친 것, 캠페인 DB에서 바뀐 것, 승인을 막는 이유, 알릴 것. 승인한 사람과 시각, 끝나지 않은 작업의 번호 | `experiment_versions`, `experiment_products`, `experiment_plan_drafts`. 초안이면 캠페인 DB와 견주어 지금 값으로 바꾼 뒤 준다([등록](registration.md) 4절). |
| `GET /api/campaigns/{code}/plan/products` | 분류마다 상품 코드, 이름, 가격. 행사 상품과 같은 분류가 먼저다. 행사 상품과 이미 고른 비교 상품은 뺀다. | `catalog.products`, `catalog.categories`, `catalog.sku_prices` |
| `GET /api/campaigns/{code}/metrics` | 집계 시각, 잠정치인지, 남은 날. 현재 표시(관찰 필요, 자기잠식 의심, 집계 문제, 전체 감소, 실험 종료)와 조건이 바뀐 날. 세 지표와 비교 상품의 A, B, A−B, 95% 신뢰구간, p값, 판정. 누적 결제액, 날짜별 결제액과 A−B, 기록된 사건. 그룹별 고객 수와 비율, 필요한 고객 수, 수집 상태. 구매 과정의 단계별 고객 수와 유입 경로별 조회. 빠진 날과 구간 | [지표](../data-dashboard/metrics.md)의 계산, `daily_checks`, `daily_check_metrics` |
| `GET /api/alerts` | 알림마다 종류(자기잠식 의심, 집계 문제), 캠페인, 날짜, 집계 기간, 쌓인 차이. 조사가 끝났으면 관측, 추정, 미확인, 대응 방향, 조사하지 못했으면 '조사하지 못함' | `daily_checks`, `daily_check_metrics`, `investigations` |
| `GET /api/campaigns/{code}/investigations` | 조사마다 번호, 점검한 날, 조사한 시각, 본 것, 정리, 멈춘 이유, 부탁한 조사인지, 상태(조사 중, 끝남, 조사하지 못함) | `investigations`, `investigation_hypotheses`, 아직 시작하지 않은 조사는 queue |
| `GET /api/campaigns/{code}/investigations/{investigation_id}` | 관측, 추정, 미확인, 대응 방향. 원인 후보마다 상태, 근거, 본 자료. 대안 상품 후보와 뺀 상품의 이유. 문장마다 붙은 조회 내역과 계산 내역 | `investigations`, `investigation_queries`, `investigation_hypotheses`, `alternative_candidates` |
| `GET /api/conversations` | 대화마다 번호, 제목, 처음 물은 말, 날짜, 완료했는지, '할 일 남음' 점. 볼 수 없는 대화는 뺀다. | `conversations` 가운데 `kind`가 `task`인 줄. 알림이 뜬 실험의 조사 업무가 없으면 만든다([Operis DB](operis-database.md) 3절). |
| `GET /api/conversations/{conversation_id}` | 질문과 답. 답의 문장마다 종류와 근거, 펼쳐 볼 계산 내역, 문서 조항, 과거 기록. 부탁한 조사의 결과. 끝나지 않은 질문의 글과 작업 번호. 볼 수 없는 문서를 인용한 질문과 답은 가렸다는 표시만 준다. | `investigations`, `investigation_queries`, 아직 시작하지 않은 질문은 queue |
| `GET /api/jobs/{job_id}/events` | 2절의 `stage`와 `source`. 볼 수 없는 대화의 작업이면 404 | PostgreSQL의 알림(2절) |
| `GET /api/campaigns/{code}/history` | 줄마다 시각, 무엇, 누가, 내용. 등록, AI 설정안, 수정 요청, 승인과 취소, 시작, 알림, 판단, 조건이 바뀜, 상품 문제, 최종 결정을 시각 순서로 준다. | `decision_timeline`, `removed_products`, `experiments`, `experiment_versions`, `experiment_plan_drafts`, `daily_checks` |
| `GET /api/campaigns/{code}/assets` | 저장할 자료마다 종류, 상품, 저장했는지, 글, 이미지를 볼 주소. 저장할 수와 저장한 수. 이미지를 보여주는 방법은 [채우기] | `record_assets`, S3 |
| `GET /api/records` | Operis로 실험한 캠페인마다 기록의 상태(작성 전, 초안, 확인함, 저장됨), 기간, 쓴 날, 전체 상품의 차이와 판정, AI 권장, 최종 결정. 2026년의 기록 두 건은 지난 기록에만 나온다(화면설계서 8.1, 9.1). | `record_drafts`, `promotion_records`, `decisions` |
| `GET /api/campaigns/{code}/record` | 기록의 상태와 집계 시각, [기록 초안](../evaluation/record-draft.md) 1절의 모든 항목, 채우지 못한 이유, 마케터가 고쳤는지, 뺀 날, 고객별 기록을 지우는 날. 아직 쓰지 못했으면 빠진 기록 | `record_drafts`나 `promotion_records`, `record_assets`, `decisions`, `excluded_days`, `removed_products` |
| `GET /api/past-records` | 최종 결정까지 저장한 기록마다 행사 이름, 기간, 구좌, 상품군, 할인율, 고객 수, 세 지표, AI 권장, 최종 결정과 이유, 저장한 자료. 이번 행사와 같은 조건과 다른 조건. 없는 값은 `null`이고 화면이 '기록 없음'으로 보여준다. | `promotion_records`, `decisions`, `record_assets` |
| `GET /api/demo/reset` | 되돌리는 중, 끝남, 멈춤 가운데 하나. 멈췄으면 어느 순서에서 멈췄는지 | API가 가진 상태. 되돌리는 동안에는 DB를 읽을 수 없어 DB에 두지 않는다. 되돌리는 동안에도 이 요청은 받는다. |

**카드 [예시] · 설정안 승인**

| 칸 | 내용 |
|---|---|
| 주소 | `POST /api/campaigns/{캠페인 코드}/approval` |
| 할 수 있는 직무 | 프로모션 마케터 |
| 넣는 값 | 승인할 판의 번호. 화면에서 본 판과 지금 판이 다르면 승인하지 않는다. |
| 돌려주는 값 | 승인한 판, 승인한 사람과 시각, 실험 상태('예정') |
| 막는 때 | 최소 증가액이 빔, 기간이 겹침, 시작일이 지남([등록](registration.md) 3절) |
| 저장하는 곳 | `experiment_versions.approved_by`, `approved_at` |
| 두 번 누르면 | 이미 승인된 판이면 그 승인을 돌려준다(2절). [제안] 2026.12.29 |

**카드 · 복사해서 쓰기**

| 칸 | 내용 |
|---|---|
| 주소 | [채우기] |
| 할 수 있는 직무 | [채우기] |
| 넣는 값 | [채우기] |
| 돌려주는 값 | [채우기] 화면에 보이는 값이 모두 있어야 한다. |
| 막는 때 | [채우기] |
| 읽거나 저장하는 곳 | [채우기] |
| 두 번 누르면 | [채우기] 조회면 '-' |

## 5. 쇼핑몰과 잇기

- 쇼핑몰은 회원이 홈에 들어올 때 API에 그룹을 묻고, 답에 맞는 배너를 보여준다. 자세한 것은 [고객 배정](assignment.md) 4절에 있다. [확정] 2026.12.25
- 배너 노출·클릭, 상세 조회, 주문은 쇼핑몰이 지금처럼 시연용 DB에 직접 저장한다. [확정] 2026.12.24
- API가 오류를 내거나 답이 없으면 쇼핑몰은 기존 배너를 보여주고 구매는 계속된다(P-14, N-07).

## 6. 대시보드 자동 갱신 [확정] 2026.12.28

- 화면이 정한 간격마다 API에 숫자를 다시 묻는다(R-F04-8). 간격은 모임 3에서 정한다(N-11).
- API는 지금의 기준 시각까지 새로 보이는 노출·클릭·주문이 있을 때만 다시 계산하고, 없으면 앞서 계산한 값을 돌려준다. 여러 명이 화면을 열어도 계산은 한 번만 한다.
- **새 기록이 있는지 알아내는 방법:** 기준 시각까지의 노출, 클릭, 상세 조회, 주문, 환불의 줄 수와 가장 늦은 시각을 센다. 앞서 계산할 때와 모두 같으면 그 값을 돌려준다. 앞서 계산한 값은 상황, 날짜, 캠페인마다 따로 둔다. [제안] 2026.12.29 늦게 들어온 환불도 줄 수가 달라져 놓치지 않는다. 세는 데 걸리는 시간은 만든 뒤 재어 본다.

## 확인하는 방법

- [ ] 화면설계서의 화면을 하나씩 열고, 보이는 값이 카드의 '돌려주는 값'에 있는지 본다.
- [ ] 3절에서 저장하거나 AI에게 맡기는 줄에는 모두 카드가 있고, 나머지 줄은 '보기만 하는 API' 표에 있다.
- [ ] 저장하는 API마다 막는 때가 적혀 있다.

## 아직 정하지 않은 것

- [ ] `[채우기]`로 남은 칸
