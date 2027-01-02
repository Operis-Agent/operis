"""사내 문서를 나누고 벡터로 바꿔 상황별 DB 다섯 개에 넣는다.

  python -m operis.ingestion.documents.load 문서폴더

전에 넣은 조각을 모두 지우고 새로 넣는다. 그래서 폴더에는 넣을 문서가 다 있어야 한다.
"""

import json
import math
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import get_args

from sqlalchemy import text
from sqlalchemy.orm import Session

from operis.data_access.documents.embed import embed
from operis.data_access.operis_db.orm import operis_session
from operis.data_access.posong.connection import Scenario
from operis.ingestion.documents.split import Chunk, split_folder

_SAVED = text("""
    select distinct on (search_text) search_text, embedding::text
    from experiment.document_chunks
    where search_text = any(:texts)
""")
_INSERT = text("""
    insert into experiment.document_chunks
        (row_key, chunk_no, doc_code, doc_name, clause, version, effective_date,
         security_level, search_text, content, embedding)
    values
        (:row_key, :chunk_no, :doc_code, :doc_name, :clause, :version, :effective_date,
         :security_level, :search_text, :content, cast(:embedding as public.vector))
""")


def load_folder(folder: Path) -> int:
    """넣은 조각의 수를 준다. 벡터를 모두 만든 뒤에야 DB를 고친다."""
    chunks = split_folder(folder)
    if not chunks:
        raise ValueError(f"넣을 문서가 없다: {folder}")
    vectors = _vectors({chunk.search_text for chunk in chunks})
    for scenario in get_args(Scenario):
        with _session(scenario) as session, session.begin():
            replace_chunks(session, chunks, vectors)
    return len(chunks)


def replace_chunks(session: Session, chunks: list[Chunk], vectors: dict[str, str]) -> None:
    """부르는 쪽의 트랜잭션 안에서 지우고 넣는다. 실패하면 전에 있던 조각이 그대로 남는다."""
    session.execute(text("delete from experiment.document_chunks"))
    session.execute(
        _INSERT,
        [
            {
                "row_key": chunk.row_key,
                "chunk_no": chunk.chunk_no,
                "doc_code": chunk.label.doc_code,
                "doc_name": chunk.label.doc_name,
                "clause": chunk.clause,
                "version": chunk.label.version,
                "effective_date": chunk.label.effective_date,
                "security_level": chunk.label.security_level,
                "search_text": chunk.search_text,
                "content": chunk.content,
                "embedding": vectors[chunk.search_text],
            }
            for chunk in chunks
        ],
    )


def _vectors(texts: set[str]) -> dict[str, str]:
    """글마다 DB에 넣을 모양의 벡터. 모두 만들면 30분이 넘어, 전에 넣은 것은 다시 쓴다."""
    vectors: dict[str, str] = {}
    for scenario in get_args(Scenario):
        with _session(scenario) as session, session.begin():
            rows = session.execute(_SAVED, {"texts": list(texts - vectors.keys())})
            saved = {row.search_text: row.embedding for row in rows}
        # 모델을 바꾸기 전에 넣은 DB의 벡터는 쓰지 않는다. 같은 글의 벡터가 달라졌는지로 안다.
        if saved and _is_current(*next(iter(saved.items()))):
            vectors |= saved
    if new := sorted(texts - vectors.keys()):
        vectors |= zip(new, map(str, embed(new)), strict=True)
    return vectors


def _is_current(search_text: str, embedding: str) -> bool:
    return math.dist(embed([search_text])[0], json.loads(embedding)) < 0.01


def _session(scenario: Scenario) -> Session:
    # 문서를 넣을 때는 기준 시각을 쓰지 않는다. 시연 시계가 없는 DB에도 넣으려고 지금 시각을 준다.
    return operis_session(scenario, datetime.now(UTC))


def main() -> None:
    match sys.argv[1:]:
        case [folder]:
            count = load_folder(Path(folder))
        case _:
            sys.exit("사용법: python -m operis.ingestion.documents.load 문서폴더")
    print(f"조각 {count}개를 상황별 DB마다 넣었다")


if __name__ == "__main__":
    main()
