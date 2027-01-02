"""지어낸 문서로 확인한다. 진짜 사내 문서는 저장소에 올리지 않는다."""

from pathlib import Path

import docx
import pytest
from docx.document import Document
from docx.enum.style import WD_STYLE_TYPE
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls
from docx.styles.style import ParagraphStyle

from operis.ingestion.documents.extract import Heading, _join_lines, _join_paragraph, extract_blocks


def text_at(x: int, y: int, text: str, size: int = 10) -> str:
    return f"BT /F1 {size} Tf {x} {y} Td ({text}) Tj ET\n"


def box(x: int, y: int, width: int, height: int) -> str:
    return f"{x} {y} {width} {height} re S\n"


WATERMARK = "BT /F1 60 Tf 0.707 0.707 -0.707 0.707 120 560 Tm (XYZ) Tj ET\n"


def write_pdf(path: Path, *pages: str) -> Path:
    """쪽마다 그리는 명령을 받아 PDF를 만든다. 글꼴은 영문만 쓸 수 있다."""
    kids = " ".join(f"{4 + 2 * index} 0 R" for index in range(len(pages)))
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
    ]
    for index, drawing in enumerate(pages):
        objects += [
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800]"
            f" /Resources << /Font << /F1 3 0 R >> >> /Contents {5 + 2 * index} 0 R >>",
            f"<< /Length {len(drawing.encode('cp1252'))} >>\nstream\n{drawing}endstream",
        ]
    data = b"%PDF-1.4\n"
    offsets: list[int] = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(data))
        data += f"{number} 0 obj\n{body}\nendobj\n".encode("cp1252")
    xref = len(data)
    entries = "".join(f"{offset:010d} 00000 n \n" for offset in offsets)
    size = len(objects) + 1
    data += f"xref\n0 {size}\n0000000000 65535 f \n{entries}".encode()
    data += f"trailer << /Size {size} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    path.write_bytes(data)
    return path


def test_pdf_keeps_order_and_drops_watermark_and_footer(tmp_path: Path) -> None:
    table = (
        box(50, 600, 100, 40)
        + box(150, 600, 100, 40)
        + box(50, 560, 100, 40)
        + box(150, 560, 100, 40)
        + text_at(55, 615, "Code")
        + text_at(155, 615, "Rate")
        + text_at(55, 585, "PRD-")
        + text_at(55, 570, "00001")
        + text_at(155, 585, "up to")
        + text_at(155, 570, "30%")
    )
    first = text_at(50, 700, "Article 1") + table + text_at(50, 500, "After the table")
    path = write_pdf(
        tmp_path / "rule.PDF",
        WATERMARK + first + text_at(250, 30, "Rule \xb7 v1.3 \xb7 1 / 2"),
        WATERMARK
        + text_at(50, 700, "1. 1 / 2 of the fee")
        + text_at(250, 30, "Rule \xb7 v1.3 \xb7 2 / 2"),
    )
    assert extract_blocks(path) == [
        "Article 1",
        [["Code", "Rate"], ["PRD-00001", "up to 30%"]],
        "After the table",
        "1. 1 / 2 of the fee",
    ]


def test_last_line_that_is_not_a_footer_stays(tmp_path: Path) -> None:
    path = write_pdf(
        tmp_path / "rule.pdf", text_at(50, 700, "Article 1") + text_at(50, 30, "1 / 2")
    )
    assert extract_blocks(path) == ["Article 1", "1 / 2"]


def test_pdf_joins_lines_of_a_paragraph(tmp_path: Path) -> None:
    path = write_pdf(
        tmp_path / "rule.pdf",
        text_at(50, 700, "Discount rule", size=13)
        + text_at(50, 680, "Codes such as PRD-")
        + text_at(50, 664, "00001 are kept")
        + text_at(50, 648, "together.")
        + text_at(50, 632, "1. A new item")
        + text_at(50, 600, "Far from the line above,")
        + text_at(50, 30, "Rule \xb7 v1.3 \xb7 1 / 2"),
        text_at(50, 700, "it goes on.") + text_at(50, 680, "Next title", size=11),
    )
    blocks = extract_blocks(path)
    assert blocks == [
        "Discount rule",
        "Codes such as PRD-00001 are kept together.",
        "1. A new item",
        "Far from the line above, it goes on.",
        "Next title",
    ]
    assert [isinstance(block, Heading) for block in blocks] == [True, False, False, False, True]


@pytest.mark.parametrize(
    "tag", ["ins", "del", "moveTo", "sdt", "fldSimple", "smartTag", "customXml"]
)
def test_word_text_that_would_be_skipped_stops(tmp_path: Path, tag: str) -> None:
    document = docx.Document()
    document.add_paragraph("기한은 7일이다.")._p.append(parse_xml(f"<w:{tag} {nsdecls('w')}/>"))
    document.save(str(tmp_path / "a.docx"))
    with pytest.raises(ValueError, match="변경 내용 추적, 콘텐츠 컨트롤"):
        extract_blocks(tmp_path / "a.docx")


def test_only_list_marks_start_a_new_paragraph() -> None:
    assert _join_paragraph("기록할", "것. 그 밖에는") == "기록할 것. 그 밖에는"
    assert _join_paragraph("나. 둘째", "다. 셋째") is None


def test_pdf_joins_a_table_that_crosses_pages(tmp_path: Path) -> None:
    def table(y: int, *rows: str) -> str:
        return "".join(
            box(50, y - 20 * index, 100, 20) + text_at(55, y - 20 * index + 5, row)
            for index, row in enumerate(rows)
        )

    path = write_pdf(
        tmp_path / "rule.pdf",
        table(600, "Code", "A"),
        table(700, "Code", "B") + table(500, "Code", "C"),
        table(700, "Other", "D"),
    )
    assert extract_blocks(path) == [
        [["Code"], ["A"], ["B"]],
        [["Code"], ["C"]],
        [["Other"], ["D"]],
    ]


@pytest.mark.parametrize(
    ("cell", "joined"),
    [
        ("PRD-\n00001\n디어맨션\n롱패딩", "PRD-00001 디어맨션 롱패딩"),
        ("파손·\n오품", "파손·오품"),
        ("파손\n·오품", "파손·오품"),
        ("MD/\n운영팀장", "MD/운영팀장"),
        ("가나다 ((주)\n가나다상사)", "가나다 ((주)가나다상사)"),
        ("제11조~\n제14조", "제11조~제14조"),
        ("2026.11.30 ~\n2026.12.13", "2026.11.30 ~ 2026.12.13"),
        ("담당 MD →\n대표", "담당 MD → 대표"),
    ],
)
def test_join_lines_in_a_cell(cell: str, joined: str) -> None:
    assert _join_lines(cell) == joined


def add_list(document: Document, *levels: tuple[str, str], extra: str = "") -> str:
    """번호 목록을 하나 만들고 numId를 준다. levels는 단계마다 (형식, 모양)이다."""
    numbering = document.part.numbering_part.element
    list_id = str(900 + len(numbering.xpath("w:num")))
    marks = "".join(
        f'<w:lvl w:ilvl="{level}"><w:start w:val="1"/><w:numFmt w:val="{number_format}"/>'
        f'<w:lvlText w:val="{label}"/></w:lvl>'
        for level, (number_format, label) in enumerate(levels)
    )
    abstract = f'<w:abstractNum {nsdecls("w")} w:abstractNumId="{list_id}">{marks}</w:abstractNum>'
    numbering.insert(0, parse_xml(abstract))
    numbering.append(
        parse_xml(
            f'<w:num {nsdecls("w")} w:numId="{list_id}">'
            f'<w:abstractNumId w:val="{list_id}"/>{extra}</w:num>'
        )
    )
    return list_id


def add_item(document: Document, list_id: str, text: str, level: int = 0) -> None:
    properties = document.add_paragraph(text)._p.get_or_add_pPr()
    properties.append(
        parse_xml(
            f'<w:numPr {nsdecls("w")}><w:ilvl w:val="{level}"/>'
            f'<w:numId w:val="{list_id}"/></w:numPr>'
        )
    )


def add_same_shape(document: Document, list_id: str) -> str:
    """list_id와 같은 모양을 쓰는 목록을 하나 더 만든다."""
    document.part.numbering_part.element.append(
        parse_xml(
            f'<w:num {nsdecls("w")} w:numId="{list_id}1">'
            f'<w:abstractNumId w:val="{list_id}"/></w:num>'
        )
    )
    return f"{list_id}1"


def saved(document: Document, tmp_path: Path) -> Path:
    path = tmp_path / "sop.docx"
    document.save(str(path))
    return path


def test_word_restores_numbers_and_keeps_order(tmp_path: Path) -> None:
    document = docx.Document()
    steps = add_list(document, ("decimal", "%1."), ("decimal", "%1.%2"))
    other = add_list(document, ("decimal", "%1)"))
    dots = add_list(document, ("bullet", "o"))
    document.add_heading(" ", level=2)
    document.add_heading("6-4. 대응", level=3)
    add_item(document, steps, "기간을 정한다")
    add_item(document, steps, "시작일", level=1)
    add_item(document, steps, "종료일", level=1)
    table = document.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "담당\nMD"
    table.cell(0, 1).text = "결재"
    add_item(document, steps, "표시한다")
    add_item(document, steps, "다시 세는 하위 번호", level=1)
    add_item(document, other, "다른 목록")
    add_item(document, dots, "점")
    document.add_paragraph("")
    document.add_paragraph("첫 줄\n둘째 줄")

    blocks = extract_blocks(saved(document, tmp_path))
    assert [block for block in blocks if isinstance(block, Heading)] == ["6-4. 대응"]
    assert blocks == [
        "6-4. 대응",
        "1. 기간을 정한다",
        "1.1 시작일",
        "1.2 종료일",
        [["담당 MD", "결재"]],
        "2. 표시한다",
        "2.1 다시 세는 하위 번호",
        "1) 다른 목록",
        "- 점",
        "첫 줄",
        "둘째 줄",
    ]


def test_merged_cells_count_their_number_once(tmp_path: Path) -> None:
    document = docx.Document()
    steps = add_list(document, ("decimal", "%1."))
    table = document.add_table(rows=3, cols=2)
    table.cell(0, 0).merge(table.cell(0, 1))
    table.cell(1, 0).merge(table.cell(2, 0))
    for row, text in ((0, "가로"), (1, "세로")):
        add_item(document, steps, text)
        paragraph = document.paragraphs[-1]._p
        table.cell(row, 0).paragraphs[0]._p.getparent().replace(
            table.cell(row, 0).paragraphs[0]._p, paragraph
        )
    add_item(document, steps, "표 다음")

    assert extract_blocks(saved(document, tmp_path)) == [
        [["1. 가로", "1. 가로"], ["2. 세로", ""], ["2. 세로", ""]],
        "3. 표 다음",
    ]


def test_table_inside_a_cell_stops(tmp_path: Path) -> None:
    document = docx.Document()
    cell = document.add_table(rows=1, cols=1).cell(0, 0)
    cell.text = "바깥 칸"
    cell.add_table(rows=1, cols=1)
    with pytest.raises(ValueError, match="바깥 칸"):
        extract_blocks(saved(document, tmp_path))


@pytest.mark.parametrize(
    ("number_format", "extra"),
    [
        ("ganada", ""),
        ("decimal", '<w:lvlOverride w:ilvl="0"><w:startOverride w:val="1"/></w:lvlOverride>'),
    ],
)
def test_unknown_numbers_stop(tmp_path: Path, number_format: str, extra: str) -> None:
    document = docx.Document()
    add_item(document, add_list(document, (number_format, "%1."), extra=extra), "기안한다")
    with pytest.raises(ValueError, match="기안한다"):
        extract_blocks(saved(document, tmp_path))


def test_lists_with_the_same_shape_keep_counting(tmp_path: Path) -> None:
    document = docx.Document()
    first = add_list(document, ("decimal", "%1."))
    add_item(document, first, "기안한다")
    add_item(document, add_same_shape(document, first), "결재한다")
    assert extract_blocks(saved(document, tmp_path)) == ["1. 기안한다", "2. 결재한다"]


def test_list_starting_at_a_lower_level_stops(tmp_path: Path) -> None:
    document = docx.Document()
    steps = add_list(document, ("decimal", "%1."), ("decimal", "%1.%2"))
    add_item(document, steps, "기안한다", level=1)
    with pytest.raises(ValueError, match="기안한다"):
        extract_blocks(saved(document, tmp_path))


@pytest.mark.parametrize("name", ["List Number", "물려받은 스타일"])
def test_numbers_from_a_style_stop(tmp_path: Path, name: str) -> None:
    document = docx.Document()
    child = document.styles.add_style("물려받은 스타일", WD_STYLE_TYPE.PARAGRAPH)
    assert isinstance(child, ParagraphStyle)
    child.base_style = document.styles["List Number"]
    document.add_paragraph("기안한다", style=name)
    with pytest.raises(ValueError, match="기안한다"):
        extract_blocks(saved(document, tmp_path))


def test_other_files_are_rejected(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="memo.md"):
        extract_blocks(tmp_path / "memo.md")
