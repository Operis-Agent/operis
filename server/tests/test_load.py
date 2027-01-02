"""지어낸 문서와 지어낸 벡터로 확인한다. 진짜 모델은 2.3GB라 여기서 부르지 않는다."""

from datetime import datetime
from pathlib import Path
from typing import get_args

import docx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from operis.data_access.posong.connection import Scenario
from operis.ingestion.documents import load
from operis.ingestion.documents.split import split_folder

_ROWS = text('select * from experiment.document_chunks order by row_key collate "C", chunk_no')


def write_policy(folder: Path, *articles: str) -> None:
    document = docx.Document()
    document.add_heading("프로모션 운영 정책", level=1)
    cover = [("보안 등급", "대외비"), ("현재 버전", "v1.1"), ("시행일", "2027.01.04")]
    table = document.add_table(rows=len(cover), cols=2)
    for row, values in zip(table.rows, cover, strict=True):
        for cell, value in zip(row.cells, values, strict=True):
            cell.text = value
    for article in articles:
        document.add_paragraph(article)
    document.save(str(folder / "정책.docx"))


class FakeModel:
    """글의 길이로 정한 벡터를 주고, 받은 글을 적어 둔다."""

    def __init__(self, start: float = 0.5) -> None:
        self.start = start
        self.asked: list[str] = []

    def __call__(self, texts: list[str]) -> list[list[float]]:
        self.asked += texts
        return [[self.start, len(each) / 1000] + [0.0] * 1022 for each in texts]


@pytest.fixture
def model(monkeypatch: pytest.MonkeyPatch) -> FakeModel:
    fake = FakeModel()
    monkeypatch.setattr(load, "embed", fake)
    return fake


@pytest.fixture
def opened(session: Session, monkeypatch: pytest.MonkeyPatch) -> list[Scenario]:
    """상황별 DB 대신 되돌릴 수 있는 DB 하나를 준다. 연 상황을 차례로 적는다."""
    scenarios: list[Scenario] = []

    def open_session(scenario: Scenario, as_of: datetime) -> Session:
        # 시연 시계가 없는 DB도 있어 늘 시각을 넘겨야 한다.
        assert as_of.tzinfo is not None
        scenarios.append(scenario)
        return session

    monkeypatch.setattr(load, "operis_session", open_session)
    with session.begin():
        session.execute(text("delete from experiment.document_chunks"))
    return scenarios


def saved(session: Session) -> list[dict[str, object]]:
    with session.begin():
        return [dict(row) for row in session.execute(_ROWS).mappings()]


def test_chunks_are_saved_with_labels_and_vectors(
    tmp_path: Path, session: Session, opened: list[Scenario], model: FakeModel
) -> None:
    write_policy(tmp_path, "제1조(목적) 할인 행사를 정한다.")

    count = load.load_folder(tmp_path)

    # 다섯 DB에서 전에 넣은 벡터를 읽고, 다섯 DB에 넣는다.
    assert opened == [*get_args(Scenario)] * 2
    rows = saved(session)
    chunks = sorted(split_folder(tmp_path), key=lambda chunk: (chunk.row_key, chunk.chunk_no))
    assert count == len(rows) == len(chunks) == 2
    for row, chunk in zip(rows, chunks, strict=True):
        vector = [float(each) for each in str(row.pop("embedding")).strip("[]").split(",")]
        assert vector == pytest.approx([0.5, len(chunk.search_text) / 1000] + [0.0] * 1022)
        assert row == {
            **vars(chunk.label),
            "row_key": chunk.row_key,
            "chunk_no": chunk.chunk_no,
            "clause": chunk.clause,
            "search_text": chunk.search_text,
            "content": chunk.content,
        }


@pytest.mark.usefixtures("opened")
def test_only_new_text_is_embedded_again(
    tmp_path: Path, session: Session, model: FakeModel
) -> None:
    write_policy(tmp_path, "제1조(목적) 할인 행사를 정한다.", "제2조(기간) 14일까지다.")
    load.load_folder(tmp_path)
    before = saved(session)
    model.asked.clear()

    load.load_folder(tmp_path)
    assert saved(session) == before
    # 모델이 그대로인지 보려고 하나만 다시 만든다.
    assert len(model.asked) == 1

    model.asked.clear()
    write_policy(tmp_path, "제1조(목적) 할인 행사를 정한다.", "제2조(기간) 7일까지다.")
    load.load_folder(tmp_path)
    contents = [row["content"] for row in saved(session)]
    assert len(contents) == len(before)
    assert not any("14일" in str(each) for each in contents)
    assert ["7일" in each for each in model.asked[1:]] == [True]


@pytest.mark.usefixtures("opened", "model")
def test_every_vector_is_made_again_when_the_model_changes(
    tmp_path: Path, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_policy(tmp_path, "제1조(목적) 할인 행사를 정한다.")
    load.load_folder(tmp_path)
    monkeypatch.setattr(load, "embed", FakeModel(start=-0.5))

    load.load_folder(tmp_path)

    vectors = [str(row["embedding"]) for row in saved(session)]
    assert [vector.startswith("[-0.5,") for vector in vectors] == [True, True]


@pytest.mark.usefixtures("model")
def test_old_vectors_in_one_database_are_not_mixed_in(
    tmp_path: Path, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_policy(tmp_path, "제1조(목적) 할인 행사를 정한다.")
    cover, article = split_folder(tmp_path)
    current = str(FakeModel()([cover.search_text])[0])
    old = str(FakeModel(start=-0.5)([article.search_text])[0])
    in_database = {"pre": (cover, current), "offset": (article, old)}

    def open_session(scenario: Scenario, as_of: datetime) -> Session:
        if scenario in in_database:
            chunk, vector = in_database.pop(scenario)
            with session.begin():
                load.replace_chunks(session, [chunk], {chunk.search_text: vector})
        return session

    monkeypatch.setattr(load, "operis_session", open_session)
    load.load_folder(tmp_path)

    vectors = [str(row["embedding"]) for row in saved(session)]
    assert [vector.startswith("[0.5,") for vector in vectors] == [True, True]


@pytest.mark.usefixtures("opened", "model")
def test_failure_keeps_the_previous_chunks(tmp_path: Path, session: Session) -> None:
    write_policy(tmp_path, "제1조(목적) 할인 행사를 정한다.")
    load.load_folder(tmp_path)
    before = saved(session)
    chunks = split_folder(tmp_path)
    vectors = {chunk.search_text: str([0.1] * 1024) for chunk in chunks}

    with pytest.raises(IntegrityError), session.begin():
        load.replace_chunks(session, [*chunks, chunks[0]], vectors)

    assert saved(session) == before


def test_empty_folder_stops_before_the_database_is_opened(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="넣을 문서가 없다"):
        load.load_folder(tmp_path)
