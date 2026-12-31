# 설계 문서

```text
docs/
├── 업무분담표.md                   누가 무엇을 쓰는지, 처음 시작하는 방법
├── 업무_연결과_계약.md              서로 넘길 값의 모양과 쓰는 순서
├── 팀원과_같이_볼_것.md             이미 정한 것과 그 이유
├── planning/                    기획서 (01~07)
├── common/                      공통 설계와 의사결정 기록
├── investigation/               조사 흐름
├── tools/                       도구와 안전장치
├── chat/                        대화와 A/B 설계
├── evaluation/                  실험과 검증
├── data-dashboard/              지표, 매일 점검, 종료 후 권장, 화면 (AI가 쓰고 팀이 확인)
├── infra-api/                   등록, 고객 배정, API, DB, 배포 (AI가 쓰고 팀이 확인)
└── archive/                     이전 설계의 결정 기록 (보관용. 따르지 않는다)
```

## 폴더마다 맡는 파트

| 폴더 | 맡는 파트 | 함께 볼 코드 (`server/src/operis`) |
|---|---|---|
| `investigation/` | 조사 흐름 | `agent/investigation`, `agent/llm`, `rules`의 점검과 알림, `api`의 공통 틀 |
| `tools/` | 도구와 안전장치 | `data_access/tools`, `data_access/posong`, `agent/answer_check`, `rules`의 대안 상품 조건 |
| `chat/` | 대화와 A/B 설계 | `agent/chat`, `agent/experiment_plan`, `data_access/documents`, `ingestion` |
| `evaluation/` | 실험과 검증 | `agent/record_draft`, `worker`, `data_access/operis_db` |

`evaluation/chat-answers.md`는 조사 흐름과 도구와 안전장치가 쓴다. 누가 어느 파트인지는 [업무분담표](업무분담표.md) 1절에, 나머지 규칙은 [AGENTS.md](../AGENTS.md)에 있다.

## 처음 시작하는 사람

[업무분담표](업무분담표.md) 0절의 시작 글을 새 Claude 세션에 붙여넣는다.

'예전 설계 2.2-1'처럼 적힌 번호는 [이전 설계의 결정 기록](archive/previous-decisions.md)에 있는 결정이다.
