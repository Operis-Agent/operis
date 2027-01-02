"""지어낸 문서로 확인한다. 문서 이름과 코드는 공개된 설계 문서에 있는 것만 쓴다."""

import re
from datetime import date
from pathlib import Path

import docx
import pytest

from operis.contracts.document_search import can_read
from operis.ingestion.documents.split import Chunk, Label, split_document, split_folder

type Part = str | tuple[int, str] | list[list[str]]

POLICY_COVER = [
    ["회사", "가나다상사"],
    ["보안 등급", "대외비"],
    ["현재 버전", "v1.1"],
    ["시행일", "2027.01.04"],
]


def write(path: Path, title: str, *parts: Part) -> Path:
    """글은 문단, (단계, 글)은 제목, 나머지는 표로 쓴다."""
    document = docx.Document()
    document.add_heading(title, level=1)
    for part in parts:
        if isinstance(part, str):
            document.add_paragraph(part)
        elif isinstance(part, tuple):
            document.add_heading(part[1], level=part[0])
        else:
            table = document.add_table(rows=len(part), cols=len(part[0]))
            for row, values in zip(table.rows, part, strict=True):
                for cell, value in zip(row.cells, values, strict=True):
                    cell.text = value
    path.parent.mkdir(parents=True, exist_ok=True)
    document.save(str(path))
    return path


def by_key(chunks: list[Chunk]) -> dict[tuple[str, int], Chunk]:
    return {(chunk.row_key, chunk.chunk_no): chunk for chunk in chunks}


def test_policy_is_split_by_paragraph_and_read_by_article(tmp_path: Path) -> None:
    path = write(
        tmp_path / "정책.docx",
        "프로모션 운영 정책",
        POLICY_COVER,
        (2, "개정 이력"),
        [["버전", "시행일"], ["v1.1", "2027.01.04"]],
        (2, "제1장 총칙"),
        "제1조(목적) 할인 행사를 정한다.",
        "제2조(할인율(정률))",
        "① 할인율은 15%까지다.",
        "1. 예외는 없다.",
        "② 다음 표를 따른다.",
        [["종류", "한도"], ["쿠폰", "10%"], ["특가", ""]],
        "제2조의2(기간)",
        "① 14일까지다.",
        (2, "부칙"),
        "이 정책은 2027년 1월 4일부터 시행한다.",
        (2, "변경 이력"),
        "없음",
    )
    chunks = split_document(path)

    assert [(chunk.row_key, chunk.chunk_no, chunk.clause) for chunk in chunks] == [
        ("POL-PROMO/v1.1/문서 정보", 1, "문서 정보"),
        ("POL-PROMO/v1.1/개정 이력", 1, "개정 이력"),
        ("POL-PROMO/v1.1/1", 1, "제1조"),
        ("POL-PROMO/v1.1/2/1", 1, "제2조"),
        ("POL-PROMO/v1.1/2/2", 1, "제2조"),
        ("POL-PROMO/v1.1/2의2/1", 1, "제2조의2"),
        ("POL-PROMO/v1.1/부칙", 1, "부칙"),
    ]
    assert {chunk.label for chunk in chunks} == {
        Label("POL-PROMO", "프로모션 운영 정책", "v1.1", date(2027, 1, 4), "대외비")
    }
    assert "보안 등급: 대외비" in chunks[0].content
    assert chunks[2].content == "제1조(목적)\n할인 행사를 정한다."
    found = chunks[4]
    assert found.search_text == (
        "프로모션 운영 정책 제2조(할인율(정률))\n"
        "② 다음 표를 따른다.\n종류: 쿠폰 | 한도: 10%\n종류: 특가"
    )
    assert found.content == (
        "제2조(할인율(정률))\n① 할인율은 15%까지다.\n1. 예외는 없다.\n"
        "② 다음 표를 따른다.\n종류: 쿠폰 | 한도: 10%\n종류: 특가"
    )


def test_previous_version_has_the_same_code(tmp_path: Path) -> None:
    cover = [["버전", "v1.0"], ["시행일", "2024.11.04"], ["보안 등급", "일반"]]
    path = write(
        tmp_path / "a.docx", "배송 정책 (구판 v1.0)", "효력 없음.", cover, "제1조(목적) 출고."
    )
    assert split_document(path)[-1].label == Label(
        "POL-DELIVERY", "배송 정책", "v1.0", date(2024, 11, 4), "일반"
    )


def test_long_article_is_split_by_table_row_and_packed_text(tmp_path: Path) -> None:
    rows = [["업무", "결재"], *([f"업무 {number}", "가" * 300] for number in range(5))]
    path = write(
        tmp_path / "a.docx",
        "위임전결규정",
        POLICY_COVER,
        "제1조(결재권자)",
        "① " + "나" * 300,
        "1. " + "다" * 300,
        "결재 표",
        rows,
        "2. 끝에서 둘째",
        "3. 끝",
    )
    chunks = [chunk for chunk in split_document(path) if chunk.clause == "제1조"]

    assert {chunk.row_key for chunk in chunks} == {"POL-APPROVAL/v1.1/1/1"}
    assert [chunk.chunk_no for chunk in chunks] == list(range(1, 9))
    assert [chunk.search_text.split("\n")[1][:4] for chunk in chunks] == [
        "① 나나",
        "1. 다",
        *["결재 표"] * 5,
        "2. 끝",
    ]
    assert chunks[-1].search_text.endswith("2. 끝에서 둘째\n3. 끝")
    assert chunks[2].search_text == (
        f"위임전결규정 제1조(결재권자)\n결재 표\n업무: 업무 0 | 결재: {'가' * 300}"
    )
    # 조가 길면 찾은 조각만 읽는다.
    assert chunks[2].content == f"제1조(결재권자)\n결재 표\n업무: 업무 0 | 결재: {'가' * 300}"


def test_long_text_above_a_table_is_not_its_name(tmp_path: Path) -> None:
    text = "① " + "나" * 300
    table = [["업무", "결재"], ["배너", "가" * 300]]
    path = write(tmp_path / "a.docx", "위임전결규정", POLICY_COVER, "제1조(결재)", text, table)
    chunks = [chunk for chunk in split_document(path) if chunk.clause == "제1조"]
    assert [chunk.search_text.split("\n", 1)[1] for chunk in chunks] == [
        text,
        f"업무: 배너 | 결재: {'가' * 300}",
    ]


@pytest.mark.parametrize(
    ("title", "dates", "effective"),
    [
        ("PG 계약서", [["계약일", "2024.10.07"]], date(2024, 10, 7)),
        (
            "택배사 계약서",
            [["계약일", "2024.10.14"], ["시행일", "2025.03.04"]],
            date(2025, 3, 4),
        ),
    ],
)
def test_contract_date_is_used_only_without_an_effective_date(
    tmp_path: Path, title: str, dates: list[list[str]], effective: date
) -> None:
    cover = [["보안 등급", "대외비"], ["현재 버전", "v1.0"], *dates]
    path = write(tmp_path / "a.docx", title, cover, "제1조(목적) 정한다.")
    assert split_document(path)[-1].label.effective_date == effective


def test_glossary_is_split_by_term(tmp_path: Path) -> None:
    path = write(
        tmp_path / "a.docx",
        "배송 정책",
        POLICY_COVER,
        "제1조(용어의 정의) 뜻은 다음과 같다.",
        '1. "출고"란 보내는 것이다.',
        '2. "회수"란 되받는 것이다.',
    )
    chunks = [chunk for chunk in split_document(path) if chunk.clause == "제1조"]
    assert [chunk.search_text.split("\n", 1)[1] for chunk in chunks] == [
        "뜻은 다음과 같다.",
        '1. "출고"란 보내는 것이다.',
        '2. "회수"란 되받는 것이다.',
    ]
    assert all("출고" in chunk.content and "회수" in chunk.content for chunk in chunks)


def test_sop_is_split_by_heading(tmp_path: Path) -> None:
    path = write(
        tmp_path / "a.docx",
        "SOP-11 행사 중 점검",
        [["문서 번호", "SOP-11"], ["보안 등급", "일반"], ["버전 / 시행일", "v1.1 / 2027.01.04"]],
        (2, "6. 대응"),
        (3, "6-4. 실험 중인 행사"),
        "① 배너를 바꾸지 않는다.",
        "1. 기록한다.",
        (3, "7.1 기준값"),
        "5%",
        (4, "FAQ-02. 언제 오나요?"),
        "내일 온다.",
    )
    chunks = split_document(path)
    assert [(chunk.row_key, chunk.clause) for chunk in chunks[1:]] == [
        ("SOP-11/v1.1/6/4", "6-4"),
        ("SOP-11/v1.1/7/1", "7.1"),
        ("SOP-11/v1.1/FAQ-02", "FAQ-02"),
    ]
    assert chunks[1].label == Label("SOP-11", "행사 중 점검", "v1.1", date(2027, 1, 4), "일반")
    assert chunks[1].content == "6-4. 실험 중인 행사\n① 배너를 바꾸지 않는다.\n1. 기록한다."


def test_empty_form_keeps_its_column_names(tmp_path: Path) -> None:
    header = ["상품", "기대 실적", "실제 실적"]
    path = write(
        tmp_path / "a.docx",
        "배송 정책",
        POLICY_COVER,
        "제1조(점검 기록)",
        [header, ["행사 상품", "", ""], ["", "", ""]],
        "제2조(서명)",
        [header],
    )
    assert [chunk.content for chunk in split_document(path)[1:]] == [
        "제1조(점검 기록)\n상품 | 기대 실적 | 실제 실적\n상품: 행사 상품",
        "제2조(서명)\n상품 | 기대 실적 | 실제 실적",
    ]


def test_contract_terms_have_a_label_per_contract(tmp_path: Path) -> None:
    header = ["계약 ID", "브랜드 ID", "버전", "분담 상한", "적용 기간", "상태"]
    path = write(
        tmp_path / "a.docx",
        "브랜드별 계약 조건표",
        [["보안 등급", "대외비"], ["기준일", "2026.12.10"], ["버전", "두지 않는다"]],
        (3, "신발"),
        "한 줄이 계약 한 건이다.",
        [
            header,
            ["7", "BRD-901", "1", "40%", "2026.01.01 ~ 2026.12.31", "현행"],
            ["8", "BRD-901", "2", "30%", "2027.01.01 ~", "변경 예정"],
        ],
    )
    chunks = by_key(split_document(path))

    assert set(chunks) == {
        ("TERMS/2026.12.10/문서 정보", 1),
        ("TERMS/2026.12.10/신발", 1),
        ("TERMS-BRD-901/1/7", 1),
        ("TERMS-BRD-901/2/8", 1),
    }
    contract = chunks["TERMS-BRD-901/2/8", 1]
    assert contract.label == Label(
        "TERMS-BRD-901", "브랜드별 계약 조건표", "2", date(2027, 1, 1), "대외비"
    )
    assert contract.clause == "계약 ID 8"
    assert contract.content == (
        "브랜드별 계약 조건표\n"
        "계약 ID: 8 | 브랜드 ID: BRD-901 | 버전: 2 | 분담 상한: 30% | 적용 기간: 2027.01.01 ~"
    )
    assert chunks["TERMS/2026.12.10/신발", 1].content == "신발\n한 줄이 계약 한 건이다."
    for chunk in chunks.values():
        assert can_read("promo_marketer", chunk.label.doc_code, "대외비")
        assert not can_read("marketing_lead", chunk.label.doc_code, "대외비")


def test_contract_table_right_after_the_cover(tmp_path: Path) -> None:
    cover = [["보안 등급", "대외비"], ["기준일", "2026.12.10"]]
    table = [["계약 ID", "브랜드 ID", "버전", "적용 기간"], ["7", "BRD-901", "1", "2026.01.01 ~"]]

    def document(table: list[list[str]]) -> Path:
        return write(
            tmp_path / "a.docx", "브랜드별 계약 조건표", cover, "한 줄이 한 건이다.", table
        )

    chunks = split_document(document(table))
    assert {chunk.row_key for chunk in chunks} == {
        "TERMS-BRD-901/1/7",
        "TERMS/2026.12.10/문서 정보",
    }
    without_version = [[*row[:2], row[3]] for row in table]
    with pytest.raises(ValueError, match="^a.docx: 계약 표에 칸이 없다: 버전$"):
        split_document(document(without_version))


def test_substitute_record_has_a_chunk_per_row(tmp_path: Path) -> None:
    path = write(
        tmp_path / "a.docx",
        "대체 상품 확인 기록",
        [["보안 등급", "일반"], ["기준일", "2026.12.24"]],
        (2, "기록"),
        [["확인 번호", "상태"], ["SUB-2026-901", "확인됨"], ["SUB-2026-902", "관계 없음"]],
    )
    chunks = split_document(path)[1:]
    assert [(chunk.row_key, chunk.clause) for chunk in chunks] == [
        ("SUBSTITUTE/2026.12.24/SUB-2026-901", "SUB-2026-901"),
        ("SUBSTITUTE/2026.12.24/SUB-2026-902", "SUB-2026-902"),
    ]
    assert "상태: 확인됨" in chunks[0].content


@pytest.mark.parametrize(
    ("number", "approval"),
    [
        (["품의 번호", "MK-2027-901"], ["결재 단계", "확정 (2027.01.19)"]),
        (["캠페인", "CMP-2027-XX"], ["확정", "마케팅팀장, 2027.01.19"]),
    ],
)
def test_approved_plan_uses_the_approval_date(
    tmp_path: Path, number: list[str], approval: list[str]
) -> None:
    cover = [number, ["보안 등급", "대외비"], ["기안일", "2027.01.02"], approval]
    path = write(tmp_path / "a.docx", "기획서 — 행사", cover, (2, "1. 행사 개요"), "할인한다.")
    chunk = split_document(path)[-1]
    assert chunk.row_key == f"{number[1]}/2027.01.19/1"
    assert chunk.label == Label(
        number[1], "기획서 — 행사", "2027.01.19", date(2027, 1, 19), "대외비"
    )


def test_change_agreement_is_confidential_without_a_cover(tmp_path: Path) -> None:
    path = write(
        tmp_path / "a.docx",
        "계약 조건 변경 합의서",
        "제1조(효력일)",
        '① 2027년 1월 1일(이하 "효력일")부터 적용한다.',
        (2, "서명란"),
        "합의일: 2026년 12월 8일",
        [["", "회사"], ["사업자등록번호", "000-00-00000"]],
    )
    chunks = split_document(path)
    assert [chunk.row_key for chunk in chunks] == ["CONTRACT-CHANGE/2026.12.08/1/1"]
    assert chunks[0].label == Label(
        "CONTRACT-CHANGE", "계약 조건 변경 합의서", "2026.12.08", date(2027, 1, 1), "대외비"
    )


@pytest.mark.parametrize(
    ("title", "row", "value", "message"),
    [
        ("새로운 정책", 0, "", "문서 코드를 정하지 않았다: 새로운 정책"),
        ("배송 정책", 1, "비밀", "보안 등급을 읽지 못했다: 비밀"),
        ("배송 정책", 2, "1판", "판을 읽지 못했다: 1판"),
        ("배송 정책", 3, "미정", "시행일을 읽지 못했다: 미정"),
    ],
)
def test_unreadable_label_stops_with_the_file_name(
    tmp_path: Path, title: str, row: int, value: str, message: str
) -> None:
    cover = [list(line) for line in POLICY_COVER]
    cover[row][1] = value
    path = write(tmp_path / "문서.docx", title, cover, "제1조(목적) 정한다.")
    with pytest.raises(ValueError, match=f"^문서.docx: {message}$"):
        split_document(path)


@pytest.mark.parametrize("rejected", ["반려", "반려 (2027.01.05)"])
def test_unapproved_or_rejected_plan(tmp_path: Path, rejected: str) -> None:
    def plan(step: str) -> Path:
        cover = [["품의 번호", "MK-2027-902"], ["보안 등급", "대외비"], ["결재 단계", step]]
        return write(tmp_path / "a.docx", "품의서", cover, (2, "1. 개요"), "할인한다.")

    assert split_document(plan("검토 중 (재무팀)")) == []
    with pytest.raises(ValueError, match=f"확정되지 않은 결재 단계다: {re.escape(rejected)}$"):
        split_document(plan(rejected))


def test_repeated_paragraph_stops(tmp_path: Path) -> None:
    path = write(
        tmp_path / "a.docx", "배송 정책", POLICY_COVER, "제1조(목적)", "① 하나", "① 또 하나"
    )
    with pytest.raises(ValueError, match="제1조에 같은 항이 두 번"):
        split_document(path)


@pytest.mark.parametrize("line", ["제7조(결재) 제1항을 따른다.", "제1조(목적) 제1항을 따른다."])
def test_reference_to_another_article_is_not_a_new_article(tmp_path: Path, line: str) -> None:
    parts = ("제1조(목적) 정한다.", "제2조(기간)", "① 결재는 위임전결규정", line)
    path = write(tmp_path / "a.docx", "배송 정책", POLICY_COVER, *parts)
    with pytest.raises(ValueError, match=f"^a.docx: 조 번호가 이어지지 않는다: {re.escape(line)}"):
        split_document(path)


def test_article_without_text_stops(tmp_path: Path) -> None:
    path = write(
        tmp_path / "a.docx", "배송 정책", POLICY_COVER, "제1조(삭제)", "제2조(목적) 정한다."
    )
    with pytest.raises(ValueError, match="제1조에 본문이 없다"):
        split_document(path)


def test_unreadable_document_stops_with_the_file_name(tmp_path: Path) -> None:
    path = write(tmp_path / "문서.docx", "배송 정책", POLICY_COVER)
    document = docx.Document(str(path))
    document.tables[0].cell(0, 0).add_table(rows=1, cols=1)
    document.save(str(path))
    with pytest.raises(ValueError, match="^문서.docx: 칸 안에 든 표"):
        split_document(path)


def test_folder_skips_brand_contracts_and_stops_on_repeated_keys(tmp_path: Path) -> None:
    parts = (POLICY_COVER, "제1조(목적) 정한다.")
    write(tmp_path / "정책" / "배송 정책.docx", "배송 정책", *parts)
    write(tmp_path / "계약" / "입점계약서_BRD-901.docx", "입점 계약서", *parts)
    write(tmp_path / "계약" / "풀필먼트계약서_BRD-901.docx", "풀필먼트 계약서", *parts)
    (tmp_path / "메모.txt").write_text("문서가 아니다", encoding="utf-8")
    assert {chunk.label.doc_code for chunk in split_folder(tmp_path)} == {"POL-DELIVERY"}

    write(tmp_path / "사본.docx", "배송 정책", *parts)
    with pytest.raises(ValueError, match="이름표가 겹친다"):
        split_folder(tmp_path)
