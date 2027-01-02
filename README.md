# Operis

패션 이커머스 프로모션의 성과를 매일 살펴보고, 이상이 보이면 AI가 원인을 조사해 마케터의 판단을 돕는 서비스. 설계를 마치고 코드를 만들기 시작했다. 코드는 아직 뼈대만 있다.

## 구조

```text
docs/                     기획서와 설계 문서
server/src/operis/
  api/                    화면과 쇼핑몰이 부르는 API (FastAPI)
  worker/                 점검 worker와 AI worker
  agent/                  원인 조사, 질의응답, 실험 설정안, 기록 초안, 답변 검사, AI 호출
  data_access/            저장소 연결, 계산, AI가 쓰는 도구(tools)
  rules/                  점검 표시, 알림, 권장의 판정
  contracts/              서로 주고받는 값의 형식
  ingestion/              사내 문서를 넣는 작업
web/                      화면 (Next.js)
```

폴더마다 부르면 안 되는 것은 [시스템 구성](docs/common/system-architecture.md) 5절에 있다.

## 실행

[uv](https://docs.astral.sh/uv/)와 Node.js 22가 필요하다.

```bash
# API: http://localhost:8000/api/health
cd server
uv sync
uv run --env-file .env uvicorn operis.api.main:app --reload   # 아래 '시연 DB'를 준비한 뒤에 켠다

# 화면: http://localhost:3000 (/api 요청은 위 API로 넘어간다)
cd web
npm install
npm run dev
```

worker는 아래 '시연 DB'를 준비하고 `alembic upgrade head`까지 실행한 뒤 켠다. 하나가 상황별 DB 다섯 개를 모두 지켜보므로 다섯 개가 다 있어야 한다. 답변 검사를 붙이기 전이라 AI worker는 `LLM_FAKE_ANSWERS`에 가짜 답 파일을 적어야 켜진다. 점검이 넣은 모든 날의 조사에 그 답을 쓰므로 시연에 쓸 DB에서는 켜지 않는다.

```bash
cd server
uv run --env-file .env python -m operis.worker check   # 점검 worker
uv run --env-file .env python -m operis.worker ai      # AI worker
```

`.env`에 `DAILY_CHECK_ENABLED=true`를 적으면 점검 worker가 매일 오전 7시에 점검하고, 보관 기간이 지난 고객별 기록을 지운다. 적지 않으면 꺼져 있다. 기준 시각이 없는 DB의 점검은 실패하고 로그에 남는다. 점검만 바로 한 번 돌리려면 아래 명령을 쓴다.

```bash
uv run --env-file .env python -m operis.worker.daily_check offset
```

조사 하나는 worker 없이 돌릴 수 있다. 그날의 점검이 저장돼 있어야 한다. 답변 검사를 붙이기 전이라 가짜 AI 답으로만 돈다. 아래는 1월 27일의 가짜 답이다. 조회와 AI 호출의 기록은 지울 수 없으니 시연에 쓸 DB에서는 돌리지 않는다.

```bash
LLM_FAKE_ANSWERS=tests/fakes/investigation_offset_0127.json uv run --env-file .env python -m operis.worker.investigation offset 1 2027-01-27
```

## 시연 DB

회사 DB를 읽는 코드를 만들거나 시험할 때 쓴다. 각자 컴퓨터에 하나씩 둔다. Docker와 팀에서 받은 덤프(`posong_demo_*.sql.gz`)가 필요하다. 덤프는 저장소에 올리지 않는다.

저장소의 맨 위 폴더에서 실행한다. `덤프폴더`만 받은 파일이 있는 폴더로 바꾼다. Windows에서는 PowerShell을 쓴다.

```bash
# 1. DB 켜기. 이 컴퓨터에서만 접속된다.
docker run -d --name operis-pg -e POSTGRES_USER=operis -e POSTGRES_PASSWORD=operis -p 127.0.0.1:5433:5432 -v operis-pgdata:/var/lib/postgresql/data pgvector/pgvector:pg16

# 2. 덤프와 읽기 전용 계정을 만드는 파일을 복사하기
docker cp "덤프폴더/." operis-pg:/dumps
docker cp server/src/operis/data_access/posong/reader_role.sql operis-pg:/dumps/

# 3. 파일마다 같은 이름의 DB를 만들어 넣기. 다 넣은 DB의 이름이 한 줄씩 나온다.
docker exec operis-pg sh -c 'until pg_isready -q -h 127.0.0.1 -U operis; do sleep 1; done; for f in /dumps/*.sql.gz; do db=$(basename $f .sql.gz); gzip -t $f && createdb -U operis $db && gzip -dc $f | psql -U operis -d $db -q -o /dev/null -v ON_ERROR_STOP=1 --single-transaction && psql -U operis -d $db -q -v ON_ERROR_STOP=1 -v password=operis_reader -f /dumps/reader_role.sql -c analyze && echo $db; done'
```

`server/.env`에 아래 세 줄을 적는다. DB 이름은 코드가 붙인다.

```text
AI_DB_URL=postgresql://operis_reader:operis_reader@127.0.0.1:5433
TEST_DB_URL=postgresql://operis:operis@127.0.0.1:5433
APP_DB_URL=postgresql://operis:operis@127.0.0.1:5433
```

덤프에 없는 칸과 테이블을 더한다. 덤프를 넣은 뒤와, 변경 파일이 새로 들어온 `main`을 받은 뒤에 실행한다. 상황별 DB에 차례로 적용하고, 이미 적용한 것은 건너뛴다.

```bash
cd server
uv sync
uv run --env-file .env alembic upgrade head
```

- 구조를 바꿀 때는 `uv run alembic revision --rev-id 0006 -m "짧은 영어 이름"`으로 변경 파일을 만든다. 번호는 마지막 파일의 다음 것으로 쓴다. 파일은 `server/src/operis/data_access/operis_db/migrations/versions/`에 생긴다.

문서 검색을 쓸 때만 사내 문서를 넣는다. 문서는 저장소에 없고 팀에서 받는다. 다른 기능은 넣지 않아도 돌아간다.

```bash
cd server
uv run --env-file .env python -m operis.ingestion.documents.load "문서폴더"
```

- 처음 한 번은 모델(2.3GB)을 내려받고, GPU가 없는 노트북에서 35분쯤 걸린다. 그다음부터는 바뀐 글만 새로 계산한다.
- 전에 넣은 조각을 모두 지우고 새로 넣으므로 폴더에는 넣을 문서가 다 있어야 한다. 다섯 개 DB가 모두 켜져 있어야 한다.

- 컴퓨터를 껐다 켜면 `docker start operis-pg`로 다시 켠다.
- 처음 상태로 되돌리려면 `docker rm -f operis-pg`와 `docker volume rm operis-pgdata`로 지우고 1번부터 다시 한다.
- 시연 시계(`experiment.demo_clock`)는 넣는 순간부터 흐르므로 여기서 넣지 않는다. 시연을 시작할 때 넣는다([회사 DB](docs/common/company-db.md) 3절). `posong_demo_offset`의 덤프에는 2026년 12월 24일부터 흐르는 시계가 이미 들어 있다.

## 검사

PR을 올리면 GitHub Actions의 `check`가 아래 검사와 비밀 값 검사를 자동으로 실행한다. 바꾼 폴더의 검사만 돌고, 문서만 바꾼 PR은 코드 검사를 건너뛴다. 올리기 전에 직접 실행해 확인한다. 명령은 Windows와 Mac에서 같다.

```bash
cd server
uv sync
uv run ruff format --check .    # 고치기: uv run ruff format .
uv run ruff check .
uv run lint-imports             # 폴더끼리 부르는 규칙
uv run pyright                  # 타입
uv run pytest
uv run --env-file .env pytest   # 시연 DB를 쓰는 테스트까지
```

시연 DB를 쓰는 테스트는 GitHub Actions에서 건너뛴다. `data_access/posong`을 고쳤으면 [시연 DB](#시연-db)를 준비해 마지막 명령으로 확인한다.

```bash
cd web
npm install
npm run format:check            # 고치기: npm run format
npm run lint
npm run build                   # 타입도 함께 검사
```

Windows에서 전부터 쓰던 폴더는 처음 한 번 `web`에서 `npm run format`과 `git add .`를 실행한다. 예전 줄바꿈(CRLF)이 남아 `format:check`가 실패하기 때문이다. 내용은 바뀌지 않는다.

## 함께 작업하는 방법

사람이 할 일만 적는다. 브랜치, 커밋, PR의 규칙과 먼저 합의할 변경은 [AGENTS.md](AGENTS.md)에 있고, 코딩 에이전트도 같은 파일을 읽는다.

1. **할 일을 Issue로 정한다.** 맡은 폴더는 [설계 문서 안내](docs/README.md)에서 확인한다.
2. **Claude를 저장소 맨 위 폴더에서 열고 Issue 번호로 시킨다.** 예: "#105 해줘". `web/` 같은 안쪽 폴더에서 열면 `AGENTS.md`의 규칙을 읽지 않을 수 있다.
3. **올라온 PR의 본문을 읽는다.** Claude가 고치고 검사한 뒤 PR을 올리고 병합까지 예약한다. '확인하지 못한 것'을 보고, 아직 병합하면 안 되면 Draft로 바꾼다.
4. **AI 리뷰와 팀원의 의견을 반영한다.** Claude에게 PR의 의견을 확인해 달라고 시킨다.
5. **기다린다.** 팀원 한 명이 승인하고 `check`와 대화 해결이 끝나면 자동으로 병합되고 브랜치가 지워진다.

리뷰를 부탁받았을 때

- 승인하면 바로 병합된다. 고칠 것이 있으면 승인하지 말고 코드 줄에 의견을 남긴다.
- 코드 PR이면 AI 리뷰 댓글을 본 뒤에 승인한다. 지금은 AI 리뷰가 끝나기 전에도 병합된다.

막히면 아래의 'AI 리뷰'와 '병합이 멈췄을 때'를 본다.

## AI 리뷰

PR을 올리거나 새 커밋을 push하면 Claude가 [리뷰 기준](REVIEW.md)으로 읽고, 댓글 하나와 `ai-review` 상태를 남긴다. PR 작성자의 Claude 구독으로 실행한다. Draft와 문서만 바꾼 PR은 리뷰하지 않는다. `server/` 안의 `.md`는 AI 지시문이므로 리뷰한다.

**지금은 관찰 기간이라 결과가 병합을 막지 않는다.** PR 10개쯤을 본 뒤 팀이 정하면 P0, P1이 있거나 리뷰를 끝내지 못한 PR의 병합을 막는다.

| 이런 때 | 할 일 |
|---|---|
| P0나 P1이 나왔고 맞는 지적이다 | 고쳐서 push한다. 새 커밋을 다시 리뷰한다. |
| 틀린 지적이다 | 작성자가 아닌 팀원이 PR에 `/ai-review-ok 이유`를 댓글로 남긴다. 리뷰한 그 커밋만 통과한다. |
| 리뷰를 끝내지 못했다 | 댓글에 적힌 이유를 해결하고, 댓글의 실행 기록에서 Re-run all jobs를 누른다. 구독 한도면 한도가 풀린 뒤에 누른다. |
| 자동 리뷰 5번을 모두 썼다 | 더 리뷰하려면 실행 기록에서 Re-run all jobs를 누른다. |

처음 한 번 각자 토큰을 등록한다. 토큰은 1년 뒤 만료되므로 그때 다시 등록한다.

1. 내 컴퓨터의 터미널에서 `claude setup-token`을 실행하고 브라우저에서 승인한다. 터미널에 토큰이 나온다.
2. 저장소 [Settings의 Environments](https://github.com/Operis-Agent/operis/settings/environments)에서 `ai-review`를 열고 Environment secrets에 넣는다. 이름은 `CLAUDE_TOKEN_` 뒤에 GitHub 아이디를 대문자로 쓰고, `-`는 `_`로 바꾼다. 예: `CLAUDE_TOKEN_SERIN_SRK`

토큰은 본인만 등록한다. 팀원에게 보내거나 채팅, AI 대화, Repository secrets에 넣지 않는다.

## 병합이 멈췄을 때

병합은 [Merge Queue](https://github.com/Operis-Agent/operis/queue/main)를 거친다. 앞의 PR과 합친 결과에서 `check`를 한 번 더 돌리고, 통과한 것만 병합한다. 아래 일은 PR 작성자가 한다.

| 이런 때 | 할 일 |
|---|---|
| `main`과 충돌한다 | 내 브랜치에서 `git merge origin/main`으로 받아 고치고 push한다. |
| Merge Queue에서 빠졌다 | [Actions](https://github.com/Operis-Agent/operis/actions/workflows/check.yml)에서 실패한 `check`를 본다. `main`을 받아 고치고 push한 뒤 병합을 다시 예약한다. |
| 코드와 관계없이 `check`가 실패했다 | 실패한 실행을 다시 돌린다(Re-run failed jobs). |
| `check`가 시작하지 않거나 병합이 움직이지 않는다 | [GitHub 상태](https://www.githubstatus.com)를 본다. 장애면 기다리고, 끝나면 병합을 다시 예약한다. |
| `main`의 `check`가 실패했다 | 팀에 알리고 다른 병합을 멈춘다. 원인이 된 PR의 Revert 버튼으로 되돌리는 PR을 올려 먼저 병합하고, 그다음 고친다. |

급해도 보호 규칙이나 필수 검사를 끄지 않는다. 규칙이 잘못돼 아무도 병합할 수 없으면 네 명이 합의한 뒤 관리자가 바꾸고, 바꾼 값을 [#92](https://github.com/Operis-Agent/operis/issues/92)에 적는다.

## 배포

화면은 Vercel에 배포한다. Root Directory를 `web`으로 지정하고, API 주소가 생기면 환경 변수 `API_ORIGIN`에 넣는다. API, worker, 쇼핑몰은 AWS EC2 한 대에서 Docker Compose로 띄운다. 자세한 것은 [배포](docs/infra-api/deployment.md)에 있다.

비밀번호, API 키, posong 데이터는 커밋하지 않는다.
