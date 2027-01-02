"""지시문 파일을 읽는다. 두는 곳과 버전은 docs/investigation/ai-client.md 4절."""

import re
from dataclasses import dataclass
from pathlib import Path

PROMPT_ROOT = Path(__file__).parents[1]  # operis/agent


@dataclass(frozen=True)
class Prompt:
    name: str
    version: str
    text: str


def read_prompt(name: str) -> Prompt:
    """`agent/<기능>/prompts/<name>.md`를 읽는다. 첫 줄의 버전은 text에 넣지 않는다."""
    files = [path for path in PROMPT_ROOT.glob("*/prompts/*.md") if path.stem == name]
    if len(files) != 1:
        raise ValueError(f"지시문 {name}의 파일이 하나여야 하는데 {len(files)}개다")
    version, _, text = files[0].read_text(encoding="utf-8").partition("\n")
    if not re.fullmatch(r"v[1-9]\d*", version):
        raise ValueError(f"지시문 {name}의 첫 줄에 v1 같은 버전이 없다")
    if not text.strip():
        raise ValueError(f"지시문 {name}에 내용이 없다")
    return Prompt(name, version, text.strip())
