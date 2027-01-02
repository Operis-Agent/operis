"""「대체 상품 확인 기록」의 줄을 상황별 DB 다섯 개에 넣는다.

  python -m operis.ingestion.documents.substitutes 파일

같은 기준일의 줄은 지우고 새로 넣고, 기준일이 다른 판의 줄은 그대로 둔다.
칸의 뜻은 docs/infra-api/operis-database.md 3-2절.
"""

import re
import sys
from calendar import monthrange
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, get_args

from sqlalchemy import text

from operis.data_access.operis_db.orm import operis_session
from operis.data_access.posong.connection import Scenario
from operis.ingestion.documents.extract import extract_blocks

_DIRECTIONS = {"양방향": "both", "단방향": "one_way", "—": None}
_STATUSES = {"확인됨": "confirmed", "대체 관계 없음 확인": "not_substitute"}
_PRODUCT_CODE = re.compile(r"PRD-\d{5}\b")
_MONTHS = re.compile(r"\((\d{4})\.(\d{2}) ~ (\d{4})\.(\d{2})\)$")

_DELETE = text("delete from experiment.substitute_confirmations where doc_as_of = :doc_as_of")
# DB에 없는 상품이면 번호가 비어 저장이 실패한다.
_INSERT = text("""
    insert into experiment.substitute_confirmations
        (doc_as_of, confirmation_code, base_product_id, target_product_id,
         direction, status, valid_from, valid_to, confirmed_on)
    values
        (:doc_as_of, :confirmation_code,
         (select product_id from catalog.products where product_code = :base_code),
         (select product_id from catalog.products where product_code = :target_code),
         :direction, :status, :valid_from, :valid_to, :confirmed_on)
""")


def load_confirmations(path: Path) -> int:
    """넣은 줄의 수를 준다. 모든 줄을 읽은 뒤에야 DB를 고친다."""
    rows = read_confirmations(path)
    for scenario in get_args(Scenario):
        # 시연 시계가 없는 DB에도 넣으려고 지금 시각을 준다.
        with operis_session(scenario, datetime.now(UTC)) as session, session.begin():
            session.execute(_DELETE, {"doc_as_of": rows[0]["doc_as_of"]})
            session.execute(_INSERT, rows)
    return len(rows)


def read_confirmations(path: Path) -> list[dict[str, Any]]:
    """한 줄이라도 읽지 못하면 멈춘다. 빠뜨리면 MD가 아니라고 한 상품을 권하게 된다."""
    tables = [block for block in extract_blocks(path) if not isinstance(block, str)]
    if any(
        row[0].startswith("SUB-") for table in tables if table[0][0] != "확인 번호" for row in table
    ):
        raise ValueError(f"머리줄이 없거나 다른 표가 있다: {path.name}")
    rows = [
        dict(zip(table[0], row, strict=True))
        for table in tables
        if table[0][0] == "확인 번호"
        for row in table[1:]
    ]
    as_of = next((row[1] for table in tables for row in table if row[0] == "기준일"), None)
    if not rows or as_of is None:
        raise ValueError(f"확인 기록의 표나 기준일이 없다: {path.name}")
    return [_read_row(_day(as_of), row) for row in rows]


def _read_row(as_of: date, row: dict[str, str]) -> dict[str, Any]:
    try:
        valid_from, valid_to = _period(row["적용 범위"])
        return {
            "doc_as_of": as_of,
            "confirmation_code": row["확인 번호"],
            "base_code": _product_code(row["기준 상품"]),
            "target_code": _product_code(row["대상 상품"]),
            "direction": _DIRECTIONS[row["방향"]],
            "status": _STATUSES[row["상태"]],
            "valid_from": valid_from,
            "valid_to": valid_to,
            "confirmed_on": _day(row["확인한 날"]),
        }
    except (KeyError, ValueError) as error:
        raise ValueError(f"{row['확인 번호']}: 읽지 못한 칸이 있다: {error}") from error


def _product_code(product: str) -> str:
    found = _PRODUCT_CODE.match(product)
    if not found:
        raise ValueError(f"상품 코드가 없다: {product}")
    return found[0]


def _period(scope: str) -> tuple[date | None, date | None]:
    """달까지만 적혀 있어 시작 달의 첫날과 끝 달의 마지막 날을 준다. 시즌만 적혀 있으면 비운다."""
    if found := _MONTHS.search(scope):
        start_year, start_month, end_year, end_month = map(int, found.groups())
        last_day = monthrange(end_year, end_month)[1]
        return date(start_year, start_month, 1), date(end_year, end_month, last_day)
    if scope.endswith("시즌"):
        return None, None
    raise ValueError(f"적용 범위를 모른다: {scope}")


def _day(day: str) -> date:
    return datetime.strptime(day, "%Y.%m.%d").date()


def main() -> None:
    match sys.argv[1:]:
        case [path]:
            count = load_confirmations(Path(path))
        case _:
            sys.exit("사용법: python -m operis.ingestion.documents.substitutes 파일")
    print(f"확인 기록 {count}줄을 상황별 DB마다 넣었다")


if __name__ == "__main__":
    main()
