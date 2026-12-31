# Operis

패션 이커머스 프로모션의 성과를 매일 살펴보고, 이상이 보이면 AI가 원인을 조사해 마케터의 판단을 돕는 서비스. 지금은 설계 단계이고 코드는 뼈대만 있다.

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
uv run uvicorn operis.api.main:app --reload

# 화면: http://localhost:3000 (/api 요청은 위 API로 넘어간다)
cd web
npm install
npm run dev
```

worker는 queue 라이브러리를 정한 뒤 연결한다. 지금 실행하면 안내 문구만 나오고 끝난다.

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
```

```bash
cd web
npm install
npm run format:check            # 고치기: npm run format
npm run lint
npm run build                   # 타입도 함께 검사
```

Windows에서 전부터 쓰던 폴더는 처음 한 번 `web`에서 `npm run format`과 `git add .`를 실행한다. 예전 줄바꿈(CRLF)이 남아 `format:check`가 실패하기 때문이다. 내용은 바뀌지 않는다.

## 함께 작업하는 방법

1. [설계 문서 안내](docs/README.md)에서 맡은 폴더를 확인한다.
2. 브랜치, 커밋, PR, 먼저 합의할 변경은 [AGENTS.md](AGENTS.md)를 따른다. 코딩 에이전트도 같은 파일을 읽는다.
3. Claude는 저장소 맨 위 폴더에서 연다. `web/` 같은 안쪽 폴더에서 열면 `AGENTS.md`의 규칙을 읽지 않을 수 있다.

## 배포

화면은 Vercel에 배포한다. Root Directory를 `web`으로 지정하고, API 주소가 생기면 환경 변수 `API_ORIGIN`에 넣는다. API, worker, 쇼핑몰은 AWS EC2 한 대에서 Docker Compose로 띄운다. 자세한 것은 [배포](docs/infra-api/deployment.md)에 있다.

비밀번호, API 키, posong 데이터는 커밋하지 않는다.
