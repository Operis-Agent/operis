"""지어낸 확인 기록으로 확인한다. 진짜 문서는 저장소에 없다."""

from datetime import date, datetime
from pathlib import Path
from typing import Any, get_args

import docx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from operis.data_access.posong.connection import Scenario
from operis.ingestion.documents import substitutes
from operis.ingestion.documents.substitutes import load_confirmations, read_confirmations

ROW = {
    "확인 번호": "SUB-2000-001",
    "기준 상품": "PRD-00001 지어낸 니트",
    "대상 상품": "PRD-00002 지어낸 가디건",
    "방향": "양방향",
    "상태": "확인됨",
    "확인한 날": "2000.01.05",
    "적용 범위": "1999 FW 시즌 (1999.09 ~ 2000.02)",
    "비고": "",
}


def write_record(folder: Path, *changes: dict[str, str], as_of: str = "2000.01.10") -> Path:
    document = docx.Document()
    document.add_heading("대체 상품 확인 기록", level=1)
    for rows in (
        [["보안 등급", "일반"], ["기준일", as_of]],
        # 칸을 설명하는 표에도 '확인 번호'가 있다.
        [["칸", "뜻"], ["확인 번호", "SUB-연도-일련번호"]],
        [list(ROW), *(list((ROW | change).values()) for change in changes)],
    ):
        table = document.add_table(rows=len(rows), cols=len(rows[0]))
        for line, values in zip(table.rows, rows, strict=True):
            for cell, value in zip(line.cells, values, strict=True):
                cell.text = value
    path = folder / "기록.docx"
    document.save(str(path))
    return path


def test_every_row_is_read(tmp_path: Path) -> None:
    path = write_record(
        tmp_path,
        {},
        {"확인 번호": "SUB-2000-002", "방향": "단방향", "적용 범위": "1999 FW 시즌"},
        {"확인 번호": "SUB-2000-003", "방향": "—", "상태": "대체 관계 없음 확인"},
    )

    first, second, third = read_confirmations(path)

    assert first == {
        "doc_as_of": date(2000, 1, 10),
        "confirmation_code": "SUB-2000-001",
        "base_code": "PRD-00001",
        "target_code": "PRD-00002",
        "direction": "both",
        "status": "confirmed",
        "valid_from": date(1999, 9, 1),
        "valid_to": date(2000, 2, 29),
        "confirmed_on": date(2000, 1, 5),
    }
    assert (second["direction"], second["valid_from"], second["valid_to"]) == (
        "one_way",
        None,
        None,
    )
    assert (third["direction"], third["status"]) == (None, "not_substitute")


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("방향", "쌍방향"),
        ("방향", ""),
        ("상태", "확인 중"),
        ("기준 상품", "지어낸 니트"),
        ("대상 상품", "PRD-000021 지어낸 가디건"),
        ("확인한 날", "2000.01"),
        ("적용 범위", ""),
        ("적용 범위", "상시"),
        ("적용 범위", "1999 FW 시즌 (1999.09.15 ~ 2000.02.10)"),
        ("적용 범위", "1999 FW 시즌 (1999.09 ~ 2000.13)"),
        ("적용 범위", "1999 FW 시즌 (1999.09 ~ 2000.02), 1월 제외"),
    ],
)
def test_unknown_value_stops_with_the_row(tmp_path: Path, name: str, value: str) -> None:
    path = write_record(tmp_path, {}, {"확인 번호": "SUB-2000-002", name: value})

    with pytest.raises(ValueError, match="SUB-2000-002"):
        read_confirmations(path)


def test_record_without_rows_stops(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match=r"기록\.docx"):
        read_confirmations(write_record(tmp_path))


@pytest.mark.parametrize(
    "first_row",
    [
        list(ROW.values()),
        ["", "니트", "가디건", "", "", "", "", ""],  # 앞쪽에서 잘린 줄의 나머지
        ["확인번호", *list(ROW)[1:]],
    ],
)
def test_table_without_header_stops(tmp_path: Path, first_row: list[str]) -> None:
    path = write_record(tmp_path, {})
    document = docx.Document(str(path))
    table = document.add_table(rows=2, cols=len(ROW))
    for line, values in zip(table.rows, (first_row, ROW.values()), strict=True):
        for cell, value in zip(line.cells, values, strict=True):
            cell.text = value
    document.save(str(path))

    with pytest.raises(ValueError, match="머리줄"):
        read_confirmations(path)


@pytest.fixture
def opened(session: Session, monkeypatch: pytest.MonkeyPatch) -> list[Scenario]:
    """상황별 DB 대신 되돌릴 수 있는 DB 하나를 준다. 연 상황을 차례로 적는다."""
    scenarios: list[Scenario] = []

    def open_session(scenario: Scenario, as_of: datetime) -> Session:
        # 시연 시계가 없는 DB도 있어 늘 시각을 넘겨야 한다.
        assert as_of.tzinfo is not None
        scenarios.append(scenario)
        return session

    monkeypatch.setattr(substitutes, "operis_session", open_session)
    with session.begin():
        session.execute(text("delete from experiment.substitute_confirmations"))
    return scenarios


def saved(session: Session) -> list[dict[str, Any]]:
    with session.begin():
        rows = session.execute(
            text("""
                select doc_as_of, confirmation_code, base.product_code as base_code,
                    target.product_code as target_code, direction, c.status,
                    valid_from, valid_to, confirmed_on
                from experiment.substitute_confirmations c
                join catalog.products base on base.product_id = base_product_id
                join catalog.products target on target.product_id = target_product_id
                order by doc_as_of, confirmation_code
            """)
        )
        return [dict(row) for row in rows.mappings()]


def test_same_edition_is_replaced_and_old_edition_stays(
    tmp_path: Path, session: Session, opened: list[Scenario]
) -> None:
    path = write_record(tmp_path, {}, as_of="1999.12.01")
    old = read_confirmations(path)
    assert load_confirmations(path) == 1
    assert opened == list(get_args(Scenario))

    load_confirmations(write_record(tmp_path, {}, {"확인 번호": "SUB-2000-002"}))
    path = write_record(tmp_path, {"방향": "—", "상태": "대체 관계 없음 확인"})
    load_confirmations(path)

    assert saved(session) == old + read_confirmations(path)


@pytest.mark.usefixtures("opened")
def test_unknown_product_keeps_the_previous_rows(tmp_path: Path, session: Session) -> None:
    load_confirmations(write_record(tmp_path, {}))
    before = saved(session)

    with pytest.raises(IntegrityError):
        load_confirmations(write_record(tmp_path, {"대상 상품": "PRD-99999 없는 상품"}))

    assert len(before) == 1
    assert saved(session) == before
