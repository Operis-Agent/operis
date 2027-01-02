"""꺼낸 글을 조항으로 나누고 이름표를 붙인다. 규칙은 docs/chat/document-search.md 2절."""

import logging
import re
from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import date
from pathlib import Path
from typing import get_args

from operis.contracts.document_search import SecurityLevel
from operis.ingestion.documents.extract import Block, Heading, extract_blocks

_logger = logging.getLogger(__name__)

# 문서에 번호가 없어 우리가 정한 코드. 볼 수 있는 직무를 이 코드로 가린다(contracts의 can_read).
_DOC_CODES = {
    "가품·상표권·디자인 카피 신고 처리 기준": "POL-IP",
    "개인정보 처리방침": "POL-PRIVACY",
    "고객 이용약관": "POL-CUSTOMER-TERMS",
    "구매확정 및 정산 정책": "POL-SETTLEMENT",
    "문서 보안 규정": "POL-DOC-SECURITY",
    "배송 정책": "POL-DELIVERY",
    "상품 등록 가이드 및 금지·제한 상품 기준": "POL-PRODUCT",
    "셀러 평가 및 페널티 정책": "POL-SELLER-RATING",
    "업무분장 규정": "POL-DUTIES",
    "위임전결규정": "POL-APPROVAL",
    "입점 심사 기준 및 절차": "POL-ONBOARDING",
    "취소·교환·반품·환불 정책": "POL-RETURN",
    "판매 수수료 정책": "POL-COMMISSION",
    "판매자 이용약관": "POL-SELLER-TERMS",
    "풀필먼트 이용 정책 및 요금표": "POL-FULFILLMENT",
    "프로모션 운영 정책": "POL-PROMO",
    "대체 상품 확인 기록": "SUBSTITUTE",
    "브랜드별 계약 조건표": "TERMS",
    "PG 계약서": "CONTRACT-PG",
    "택배사 계약서": "CONTRACT-DELIVERY",
    "표준 입점 계약서": "CONTRACT-SELLER",
    "풀필먼트 서비스 계약서": "CONTRACT-FULFILLMENT",
    "계약 조건 변경 합의서": "CONTRACT-CHANGE",
}
# 브랜드마다 거의 같아 검색 결과가 중복으로 채워진다(1절).
_BRAND_CONTRACTS = ("입점계약서_BRD-", "풀필먼트계약서_BRD-")

# 이보다 긴 항이나 절은 더 잘게 나눈다.
_LONG_UNIT = 500
_TABLE_NAME = 30
# 이보다 긴 조는 찾은 조각만 읽는다(3절).
_LONG_ARTICLE = 1500

_ARTICLE = re.compile(r"(제(\d+)조(의\d+)?)\(.+?\)(?=\s|$)")
_PARAGRAPH = re.compile(r"[①-⑳]")
_NUMBERED_HEADING = re.compile(r"(\d+(?:[-.]\d+)*|(?:TPL|FAQ)-\d+)\.? ")
_KOREAN_DATE = r"(\d{4})년 (\d{1,2})월 (\d{1,2})일"


@dataclass(frozen=True)
class Label:
    doc_code: str
    doc_name: str
    version: str
    effective_date: date
    security_level: SecurityLevel


@dataclass(frozen=True)
class Chunk:
    """document_chunks의 한 줄에서 벡터를 뺀 것."""

    label: Label
    row_key: str
    chunk_no: int
    clause: str
    search_text: str
    content: str


@dataclass(frozen=True)
class _Section:
    """조 하나이거나 제목 하나에 딸린 글."""

    key: str
    clause: str
    title: str
    is_article: bool
    blocks: list[Block] = field(default_factory=list[Block])


def split_folder(folder: Path) -> list[Chunk]:
    """폴더 안의 넣을 문서를 모두 나눈다. 하나라도 이름표를 읽지 못하면 멈춘다."""
    chunks: list[Chunk] = []
    for path in sorted(folder.rglob("*")):
        if path.suffix.lower() in (".pdf", ".docx") and not path.name.startswith(_BRAND_CONTRACTS):
            chunks += split_document(path)
    repeated = [
        key for key, count in Counter((c.row_key, c.chunk_no) for c in chunks).items() if count > 1
    ]
    if repeated:
        raise ValueError(f"이름표가 겹친다: {repeated[:5]}")
    return chunks


def split_document(path: Path) -> list[Chunk]:
    """결재가 끝나지 않은 품의서는 빈 목록을 준다."""
    try:
        blocks = extract_blocks(path)
        info = {row[0]: row[1] for row in _cover(blocks) if len(row) == 2}
        step = info.get("결재 단계", "확정")
        if step.startswith("검토 중"):
            _logger.info("결재가 끝나지 않아 넣지 않는다: %s", path.name)
            return []
        if not step.startswith("확정"):
            raise ValueError(f"확정되지 않은 결재 단계다: {step}")
        label = _read_label(blocks, info)
        return [chunk for section in _sections(blocks) for chunk in _split_section(label, section)]
    except ValueError as error:
        raise ValueError(f"{path.name}: {error}") from error


def _cover(blocks: list[Block]) -> list[list[str]]:
    """제목 아래의 표. 문서 번호, 판, 시행일, 보안 등급이 적혀 있다."""
    return next((block for block in blocks if not isinstance(block, str)), [])


def _read_label(blocks: list[Block], info: dict[str, str]) -> Label:
    title = blocks[0] if blocks else ""
    if not isinstance(title, Heading):
        raise ValueError("문서의 제목을 읽지 못했다")
    name = re.sub(r" \(구판 v[\d.]+\)$", "", title)
    code = (
        info.get("문서 번호") or info.get("품의 번호") or info.get("캠페인") or _DOC_CODES.get(name)
    )
    if code is None:
        raise ValueError(f"문서 코드를 정하지 않았다: {name}")

    level = info.get("보안 등급")
    if code == "CONTRACT-CHANGE":
        # 표지 없이 '대외비' 워터마크만 있는 문서다.
        text = "\n".join(block for block in blocks if isinstance(block, str))
        version = _as_version(_korean_date(f"합의일: {_KOREAN_DATE}", text, "합의일"))
        effective = _korean_date(rf'{_KOREAN_DATE}\(이하 "효력일"\)', text, "효력일")
        level = "대외비"
    elif day := info.get("결재 단계") or info.get("확정") or info.get("기준일"):
        effective = _dotted_date(day, "확정한 날이나 기준일")
        version = _as_version(effective)
    else:
        version, _, day = info.get("버전 / 시행일", "").partition(" / ")
        version = version or info.get("현재 버전") or info.get("버전") or ""
        effective = _dotted_date(day or info.get("시행일") or info.get("계약일") or "", "시행일")
        if not re.fullmatch(r"v\d+\.\d+", version):
            raise ValueError(f"판을 읽지 못했다: {version}")

    for security_level in get_args(SecurityLevel):
        if level == security_level:
            return Label(code, name.removeprefix(f"{code} "), version, effective, security_level)
    raise ValueError(f"보안 등급을 읽지 못했다: {level}")


def _as_version(day: date) -> str:
    return f"{day:%Y.%m.%d}"


def _dotted_date(text: str, name: str) -> date:
    found = re.search(r"(\d{4})\.(\d{2})\.(\d{2})", text)
    if not found:
        raise ValueError(f"{name}을 읽지 못했다: {text}")
    return date(int(found[1]), int(found[2]), int(found[3]))


def _korean_date(pattern: str, text: str, name: str) -> date:
    found = re.search(pattern, text)
    if not found:
        raise ValueError(f"{name}을 읽지 못했다")
    return date(int(found[1]), int(found[2]), int(found[3]))


def _sections(blocks: list[Block]) -> list[_Section]:
    sections = [_Section("문서 정보", "문서 정보", "문서 정보", is_article=False)]
    cover = _cover(blocks)
    last = (0, 1)
    for block in blocks[1:]:
        if isinstance(block, Heading):
            number = _NUMBERED_HEADING.match(block)
            clause = number[1] if number else str(block)
            key = re.sub(r"[-.]", "/", clause) if clause[0].isdigit() and number else clause
            sections.append(_Section(key, clause, str(block), is_article=False))
        elif isinstance(block, str) and (article := _ARTICLE.match(block)):
            # 본문에서 다른 조를 가리키는 글이 줄 앞에 오면 조 제목과 모양이 같다.
            now = (int(article[2]), int((article[3] or "의1")[1:]))
            if now not in ((last[0] + 1, 1), (last[0], last[1] + 1)):
                raise ValueError(f"조 번호가 이어지지 않는다: {block[:20]}")
            last = now
            section = _Section(
                article[2] + (article[3] or ""), article[1], article[0], is_article=True
            )
            if rest := block[article.end() :].strip():
                section.blocks.append(rest)
            sections.append(section)
        elif len(sections) == 1 and block is cover:
            # 표지의 표에는 머리줄이 없다.
            sections[0].blocks.extend(": ".join(row) for row in cover)
        else:
            sections[-1].blocks.append(block)
    # 서명란에는 대표자 이름, 주소, 사업자등록번호만 있다.
    return [section for section in sections if section.key != "서명란"]


def _split_section(label: Label, section: _Section) -> list[Chunk]:
    if section.is_article and not section.blocks:
        raise ValueError(f"{section.clause}에 본문이 없다")
    units: dict[str, list[Block]] = {section.key: []}
    unit = section.key
    chunks: list[Chunk] = []
    for block in section.blocks:
        if not isinstance(block, str) and block[0][0] in ("계약 ID", "확인 번호"):
            chunks += [_record_chunk(label, block[0], row) for row in block[1:]]
            continue
        if section.is_article and isinstance(block, str) and _PARAGRAPH.match(block):
            unit = f"{section.key}/{ord(block[0]) - ord('①') + 1}"
            if unit in units:
                raise ValueError(f"{section.clause}에 같은 항이 두 번 나온다: {block[:20]}")
            units[unit] = []
        units[unit].append(block)

    whole = "\n".join(
        [
            section.title,
            *(
                line
                for unit_blocks in units.values()
                for block in unit_blocks
                for line in _lines(block)
            ),
        ]
    )
    for key, unit_blocks in units.items():
        for number, piece in enumerate(_pieces(section.title, unit_blocks), start=1):
            chunks.append(
                Chunk(
                    label=label,
                    row_key=f"{label.doc_code}/{label.version}/{key}",
                    chunk_no=number,
                    clause=section.clause,
                    search_text=f"{label.doc_name} {section.title}\n{piece}",
                    content=whole if len(whole) <= _LONG_ARTICLE else f"{section.title}\n{piece}",
                )
            )
    return chunks


def _record_chunk(label: Label, header: list[str], row: list[str]) -> Chunk:
    """계약 조건표의 계약 한 건이나 대체 상품 확인 한 건. 줄마다 번호가 있다."""
    values = dict(zip(header, row, strict=True))
    clause = row[0]
    if header[0] == "계약 ID":
        if missing := {"브랜드 ID", "버전", "적용 기간"} - values.keys():
            raise ValueError(f"계약 표에 칸이 없다: {', '.join(sorted(missing))}")
        # 브랜드마다 코드를 나눠야 시행 중인 계약이 브랜드마다 하나씩 나온다.
        label = replace(
            label,
            doc_code=f"{label.doc_code}-{values['브랜드 ID']}",
            version=values["버전"],
            effective_date=_dotted_date(values["적용 기간"], "적용 기간의 시작일"),
        )
        clause = f"계약 ID {row[0]}"
        # 문서를 쓴 날의 상태라 기준 날짜와 어긋난다.
        values.pop("상태", None)
    text = _row_line(list(values), list(values.values()))
    return Chunk(
        label=label,
        row_key=f"{label.doc_code}/{label.version}/{row[0]}",
        chunk_no=1,
        clause=clause,
        search_text=f"{label.doc_name}\n{text}",
        content=f"{label.doc_name}\n{text}",
    )


def _pieces(title: str, blocks: list[Block]) -> list[str]:
    """짧으면 통째로 준다. 길면 표는 한 줄씩, 글은 묶어서 나눈다. 용어의 뜻은 늘 하나씩 나눈다."""
    is_glossary = "용어" in title
    lines = [line for block in blocks for line in _lines(block)]
    whole = "\n".join(lines)
    if not whole or whole.rstrip(".") == "없음":
        return []
    if len(whole) <= _LONG_UNIT and not is_glossary:
        return [whole]

    pieces: list[str] = []
    pack: list[str] = []
    for block in blocks:
        if isinstance(block, str) and not is_glossary:
            if pack and len("\n".join([*pack, block])) > _LONG_UNIT:
                pieces.append("\n".join(pack))
                pack = []
            pack.append(block)
            continue
        # 표 바로 위의 짧은 글은 표의 이름이라 줄마다 붙인다.
        name = [pack.pop()] if pack and len(pack[-1]) <= _TABLE_NAME else []
        if pack:
            pieces.append("\n".join(pack))
            pack = []
        pieces += ["\n".join([*name, line]) for line in _lines(block)]
    return [*pieces, "\n".join(pack)] if pack else pieces


def _lines(block: Block) -> list[str]:
    if isinstance(block, str):
        return [block]
    rows = [_row_line(block[0], row) for row in block[1:] if any(row)]
    # 빈 양식은 칸 이름이 곧 내용이다.
    if not all(any(column[1:]) for column in zip(*block, strict=True)):
        rows.insert(0, " | ".join(name for name in block[0] if name))
    return rows


def _row_line(header: list[str], row: list[str]) -> str:
    """칸마다 이름을 붙여 줄 하나만 읽어도 알게 한다."""
    return " | ".join(f"{name}: {value}" for name, value in zip(header, row, strict=True) if value)
