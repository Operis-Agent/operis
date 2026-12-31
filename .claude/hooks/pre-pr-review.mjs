// server/나 web/을 바꾼 브랜치에서 PR을 처음 만들 때 한 번 막고 /code-review를 먼저 시킨다.
import { execFileSync } from "node:child_process";
import { existsSync, readFileSync, writeFileSync } from "node:fs";

const git = (...args) => execFileSync("git", args, { encoding: "utf8" }).trim();

// 명령이 복잡하면 settings.json의 if 조건을 지나쳐 실행되므로 여기서 한 번 더 확인한다.
if (!readFileSync(0, "utf8").includes("gh pr create")) process.exit(0);
if (!git("diff", "--name-only", "origin/main...HEAD", "--", ":/server", ":/web")) process.exit(0);

const branch = git("branch", "--show-current").replaceAll("/", "-");
const mark = git("rev-parse", "--git-path", `pre-pr-review-${branch}`);
if (existsSync(mark)) process.exit(0);
writeFileSync(mark, "");
console.error(
  "PR을 만들기 전에 /code-review를 실행하고, 확인한 문제를 고친 뒤 다시 시도하세요. 이미 리뷰했다면 바로 다시 시도하세요.",
);
process.exit(2);
