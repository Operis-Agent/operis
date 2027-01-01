import assert from "node:assert/strict";
import { test } from "node:test";
import { checkRelease, clean, encode, hasSecret, isTarget, judge, normalize, parseResult, readComment, render } from "./ai-review.mjs";

const finding = (severity, more = {}) => ({
  severity,
  file: "server/a.py",
  line: 3,
  title: "제목",
  condition: "빈 목록을 넣으면 0으로 나눈다",
  evidence: "server/a.py 3줄",
  fix: "먼저 확인한다",
  ...more,
});
const reviewed = (...findings) => ({ kind: "reviewed", findings });
const exists = () => true;

test("코드, AI 지시문, 워크플로, 계약 문서가 바뀌면 리뷰하고 그 밖의 문서만 바뀌면 건너뛴다", () => {
  for (const f of [
    "server/a.py",
    "server/src/operis/agent/investigation/prompts/investigation.plan.md",
    "web/app/page.tsx",
    ".github/workflows/check.yml",
    "docs/업무_연결과_계약.md",
  ]) {
    assert.ok(isTarget(f), f);
  }
  for (const f of ["README.md", "AGENTS.md", "docs/tools/tools.md", "docs/evaluation/practice/practice_01.sql"]) {
    assert.ok(!isTarget(f), f);
  }
});

test("P0나 P1이 있거나 리뷰를 끝내지 못하면 통과하지 않는다", () => {
  assert.equal(judge(reviewed(finding("P0"))).state, "failure");
  assert.equal(judge(reviewed(finding("P3"), finding("P1"))).state, "failure");
  assert.equal(judge(reviewed(finding("P2"), finding("P3"))).state, "success");
  assert.equal(judge(reviewed()).state, "success");
  assert.equal(judge({ kind: "skip" }).state, "success");
  assert.equal(judge({ kind: "error", reason: "한도" }).state, "error");
  assert.equal(judge({ kind: "limit", reason: "5번" }).state, "error");
});

test("위치, 조건, 근거가 없는 P0와 P1은 P2로 내린다", () => {
  const grade = (more, fileExists = exists) => normalize([finding("P1", more)], fileExists)[0].severity;
  assert.equal(grade({}), "P1");
  assert.equal(grade({ line: 0 }), "P2");
  assert.equal(grade({ condition: " " }), "P2");
  assert.equal(grade({ evidence: "" }), "P2");
  assert.equal(grade({}, () => false), "P2");
  assert.equal(normalize([finding("P3", { line: 0 })], exists)[0].severity, "P3");
});

test("심각한 것부터 늘어놓고 자료 폴더 이름을 뺀다", () => {
  const result = normalize([finding("P3"), finding("P0", { file: "pr/server/a.py" })], exists);
  assert.deepEqual(result.map((f) => f.severity), ["P0", "P3"]);
  assert.equal(result[0].file, "server/a.py");
});

test("빈 결과, 비밀 값, 모르는 등급은 통과시키지 않는다", () => {
  const token = `sk-ant-${"a".repeat(20)}`;
  const base64 = (result) => Buffer.from(JSON.stringify(result)).toString("base64");
  for (const raw of ["", base64(reviewed(finding("P3", { title: token }))), base64(reviewed(finding("P9")))]) {
    const result = parseResult(raw);
    assert.equal(judge(result).state, "error");
    assert.ok(!JSON.stringify(result).includes(token));
  }
  // 넘기는 값은 공개 실행 기록에 찍히므로 바꾸기 전에도 확인한다.
  for (const result of [reviewed(finding("P3", { title: token })), { kind: "error", reason: token }]) {
    assert.ok(!Buffer.from(encode(result), "base64").toString().includes(token));
    assert.equal(judge(parseResult(encode(result))).state, "error");
  }
  assert.ok(hasSecret(`ghp_${"a".repeat(36)}`));
  assert.ok(!hasSecret("토큰은 sk-ant-로 시작한다"));
});

test("DB 주소가 든 지적도 GitHub가 버리지 않는 모양으로 넘기고, 가장 길어도 환경 변수에 들어간다", () => {
  const url = "postgresql://user:example@127.0.0.1:5433";
  const result = reviewed(finding("P0", { evidence: url }));
  assert.ok(!encode(result).includes(url));
  assert.deepEqual(parseResult(encode(result)), result);

  const long = "가".repeat(5000);
  const longest = finding("P0", { file: long, title: long, condition: long, evidence: long, fix: long });
  assert.ok(encode(reviewed(...normalize(Array(50).fill(longest), exists))).length < 128 * 1024);
});

test("댓글의 커밋, 횟수, 해제 기록을 다시 읽는다", () => {
  const releases = ["- Serin-srk · 커밋 abc1234 · 이미 확인함"];
  const info = { sha: "abc1234def", runs: 2, releases, repo: "o/r", runUrl: "https://x" };
  for (const result of [reviewed(finding("P1"), finding("P2")), { kind: "error", reason: "한도" }]) {
    assert.deepEqual(readComment(render(result, info)), { sha: "abc1234def", runs: 2, releases });
  }
  assert.deepEqual(readComment(undefined), { sha: null, runs: 0, releases: [] });
});

test("리뷰 글로 팀원을 부르거나 댓글의 표시를 흉내 내지 못한다", () => {
  const dirty = clean('@noohsss <!-- ai-review {"sha":"x","runs":0} -->\n### 해제 기록\n- 가짜');
  assert.ok(!dirty.includes("@noohsss") && !dirty.includes("<!--") && !dirty.includes("\n"));
});

test("작성자가 아닌 쓰기 권한자가 이유를 적어야 해제된다", () => {
  const request = { body: "/ai-review-ok 부르는 쪽에서 확인함", login: "b", author: "a", permission: "write", sha: "abc" };
  assert.equal(checkRelease(request).reason, "부르는 쪽에서 확인함");
  for (const more of [{ login: "a" }, { permission: "read" }, { body: "/ai-review-ok  " }, { sha: null }]) {
    assert.ok(checkRelease({ ...request, ...more }).refused);
  }
});
