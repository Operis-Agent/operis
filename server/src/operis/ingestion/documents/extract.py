"""PDF와 워드에서 글과 표를 꺼낸다. 규칙은 docs/chat/document-search.md 2절."""

import re
from collections import defaultdict
from collections.abc import Callable
from pathlib import Path
from typing import Any

import docx
import pdfplumber
from docx.document import Document
from docx.table import Table
from docx.text.paragraph import Paragraph
from pdfplumber.page import Page


class Heading(str):
    """제목 한 줄."""


# 글 한 문단(제목이면 Heading)이거나 표 하나다. 표는 줄마다 칸의 글을 담는다.
type Block = str | list[list[str]]

# 본문은 10, 제목은 10.8부터다.
_HEADING_SIZE = 10.5
# 이렇게 시작하는 줄은 앞줄과 붙어 있어도 새 문단이다.
_NEW_PARAGRAPH = re.compile(
    r"[①-⑳]|(?:\d+|[가나다라마바사아자차카타파하])\. |- |부칙 〈|제\d+조(?:의\d+)?\("
)
_FOOTER = re.compile(r"·\s*\d+\s*/\s*\d+$")
# 칸이 좁아 줄이 바뀐 자리 가운데 원래 붙어 있던 곳. 나머지는 띄어 쓴 곳으로 본다.
_UNSPACED_BREAK = re.compile(r"(?<=[-·/])\n|\n(?=·)|(?<=[)~])\n(?=[가-힣])")


def extract_blocks(path: Path) -> list[Block]:
    """문서에 나온 순서대로 준다."""
    match path.suffix.lower():
        case ".pdf":
            with pdfplumber.open(path) as pdf:
                return _join_pages([_page_blocks(page) for page in pdf.pages])
        case ".docx":
            return _word_blocks(docx.Document(str(path)))
        case _:
            raise ValueError(f"PDF나 워드가 아니다: {path.name}")


def _page_blocks(page: Page) -> list[Block]:
    page = page.filter(_is_level)
    tables = page.find_tables()
    boxes = [table.bbox for table in tables]
    text = page.filter(lambda item: not any(_is_inside(item, box) for box in boxes))

    lines = text.extract_text_lines()
    if lines and _FOOTER.search(lines[-1]["text"]):
        lines.pop()
    placed: list[tuple[float, float, Block]] = [
        (line["top"], line["bottom"], _line_block(line)) for line in lines
    ]
    for table in tables:
        rows = [[_join_lines(cell or "") for cell in row] for row in table.extract()]
        placed.append((table.bbox[1], table.bbox[3], rows))

    blocks: list[Block] = []
    end = 0.0
    for top, bottom, block in sorted(placed, key=lambda item: item[0]):
        # 문단 안의 줄 사이는 한 줄 높이보다 좁고, 문단 사이는 넓다.
        is_near = top - end < bottom - top
        if is_near and blocks and (joined := _join_paragraph(blocks[-1], block)):
            blocks[-1] = joined
        else:
            blocks.append(block)
        end = bottom
    return blocks


def _line_block(line: dict[str, Any]) -> str:
    is_heading = max(char["size"] for char in line["chars"]) > _HEADING_SIZE
    return Heading(line["text"]) if is_heading else line["text"]


def _join_paragraph(last: Block, block: Block) -> str | None:
    """문단 중간에서 바뀐 줄이면 이은 글을 준다."""
    if not isinstance(last, str) or not isinstance(block, str):
        return None
    if isinstance(last, Heading) or isinstance(block, Heading) or _NEW_PARAGRAPH.match(block):
        return None
    return last + block if last.endswith(("-", "·", "/")) else f"{last} {block}"


def _join_pages(pages: list[list[Block]]) -> list[Block]:
    """쪽을 넘어간 문단과 표를 잇는다. 이어진 표는 쪽마다 머리줄이 되풀이된다."""
    blocks: list[Block] = []
    for page in pages:
        if blocks and page:
            last, first = blocks[-1], page[0]
            if joined := _join_paragraph(last, first):
                blocks[-1] = joined
                page = page[1:]
            elif not isinstance(last, str) and not isinstance(first, str) and last[0] == first[0]:
                last.extend(first[1:])
                page = page[1:]
        blocks += page
    return blocks


def _is_level(item: dict[str, Any]) -> bool:
    """워터마크는 기울어진 글자다. pdfplumber의 upright는 45도쯤 기운 글자도 바르다고 본다."""
    return item["object_type"] != "char" or abs(item["matrix"][1]) < 1e-3


def _is_inside(item: dict[str, Any], box: tuple[float, float, float, float]) -> bool:
    x0, top, x1, bottom = box
    x, y = (item["x0"] + item["x1"]) / 2, (item["top"] + item["bottom"]) / 2
    return x0 <= x <= x1 and top <= y <= bottom


def _join_lines(cell: str) -> str:
    return _UNSPACED_BREAK.sub("", cell).replace("\n", " ")


def _word_blocks(document: Document) -> list[Block]:
    # python-docx는 이 안의 글을 알리지 않고 건너뛴다.
    skipped = ("ins", "del", "moveTo", "sdt", "fldSimple", "smartTag", "customXml")
    if document.element.body.xpath(" | ".join(f".//w:{tag}" for tag in skipped)):
        raise ValueError(
            "변경 내용 추적, 콘텐츠 컨트롤, 단순 필드, 스마트 태그, 사용자 XML이 남아 있다"
        )
    text = _numbered_text(document)
    blocks: list[Block] = []
    for item in document.iter_inner_content():
        if isinstance(item, Table):
            blocks.append(_word_rows(item, text))
        elif item.style is not None and (item.style.name or "").startswith("Heading"):
            if title := text(item).replace("\n", " ").strip():
                blocks.append(Heading(title))
        else:
            blocks += [line for line in text(item).split("\n") if line.strip()]
    return blocks


def _word_rows(table: Table, text: Callable[[Paragraph], str]) -> list[list[str]]:
    """합친 칸은 차지한 자리마다 같은 글을 준다."""
    texts: dict[Any, str] = {}
    rows: list[list[str]] = []
    for row in table.rows:
        cells = row.cells
        for cell in cells:
            if cell.tables:
                raise ValueError(f"칸 안에 든 표는 꺼내지 못한다: {cell.text[:30]}")
            if cell._tc not in texts:
                texts[cell._tc] = " ".join(map(text, cell.paragraphs)).replace("\n", " ")
        rows.append([texts[cell._tc] for cell in cells])
    return rows


def _numbered_text(document: Document) -> Callable[[Paragraph], str]:
    """워드가 그릴 때 붙이는 번호까지 넣은 글을 준다. 문서에 나온 순서대로 한 번씩만 부른다.

    모르는 모양의 번호가 있으면 멈춘다. 틀린 번호를 붙이면 없는 조항을 근거로 대게 된다.
    """
    counts: defaultdict[str, dict[int, int]] = defaultdict(dict)

    def text(paragraph: Paragraph) -> str:
        list_id = _first(paragraph._p, "w:pPr/w:numPr/w:numId/@w:val")
        style: Any = paragraph.style if list_id is None else None
        while style is not None:
            if _first(style.element, "w:pPr/w:numPr/w:numId/@w:val") is not None:
                raise ValueError(f"스타일에 걸린 번호는 되살리지 못한다: {paragraph.text[:30]}")
            style = style.base_style
        if list_id in (None, "0"):
            return paragraph.text
        level = int(_first(paragraph._p, "w:pPr/w:numPr/w:ilvl/@w:val") or 0)

        numbering = document.part.numbering_part.element
        shape_id = _first(numbering, f"w:num[@w:numId='{list_id}']/w:abstractNumId/@w:val")
        shape = f"w:abstractNum[@w:abstractNumId='{shape_id}']/w:lvl[@w:ilvl='{level}']"
        number_format = _first(numbering, f"{shape}/w:numFmt/@w:val")
        if number_format == "bullet":
            return f"- {paragraph.text}"
        restarted = _first(numbering, f"w:num[@w:numId='{list_id}']/w:lvlOverride/@w:ilvl")
        if shape_id is None or number_format != "decimal" or restarted is not None:
            raise ValueError(f"되살리지 못하는 번호다({number_format}): {paragraph.text[:30]}")

        seen = counts[shape_id]  # 같은 모양을 쓰는 목록은 워드가 번호를 이어서 센다
        seen[level] = (
            seen.get(level, int(_first(numbering, f"{shape}/w:start/@w:val") or 1) - 1) + 1
        )
        for deeper in [other for other in seen if other > level]:
            del seen[deeper]
        label = _first(numbering, f"{shape}/w:lvlText/@w:val") or ""
        for number_level, number in seen.items():
            label = label.replace(f"%{number_level + 1}", str(number))
        if "%" in label:
            raise ValueError(f"위 단계 없이 시작한 번호다({label}): {paragraph.text[:30]}")
        return f"{label} {paragraph.text}"

    return text


def _first(element: Any, path: str) -> str | None:
    found = element.xpath(path)
    return str(found[0]) if found else None
