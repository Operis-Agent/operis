"""질문에 맞는 조항을 찾는다. 규칙은 docs/chat/document-search.md 3, 4절이다."""

import math
import re
from collections import Counter
from dataclasses import dataclass
from datetime import date
from itertools import chain
from typing import Any

import psycopg
from psycopg.rows import class_row, dict_row

from operis.contracts.document_search import AskerRole, CompanyDocument, can_read
from operis.data_access.documents.embed import embed_questions

# 뜻이 가까운 순위와 낱말이 겹치는 순위를 1 : 0.25로 합친다.
_KEYWORD_WEIGHT = 0.25
# 앞 순위끼리의 점수 차이를 줄이는 값. 순위를 합칠 때 흔히 60을 쓴다.
_RANK_OFFSET = 60
# BM25에서 흔히 쓰는 값. 같은 낱말이 되풀이될 때와 글이 길 때 점수를 얼마나 누를지 정한다.
_REPEAT, _LENGTH = 1.5, 0.75

# 품의서는 어느 절을 찾아도 행사 개요(1절)와 할인 표(2절)를 함께 읽어야 뜻이 통한다.
_PROPOSAL = "MK-"
_BASICS = ("1", "2")

_EDITIONS = """
    select doc_code, version, security_level, age = 1 as is_current
    from (
        select doc_code, version, security_level,
               row_number() over (partition by doc_code order by effective_date desc) as age
        from experiment.document_chunks
        where effective_date <= %s
        group by doc_code, version, security_level, effective_date
    ) as started
    where age <= %s
"""
# 찾을 말의 벡터는 목록째 한 번에 바꾼다. 하나씩 바꾸면 조각마다 다시 읽어 20배 느리다.
_PIECES = """
    select row_key, chunk_no, search_text,
           md5(concat(doc_code, version, content)) as content_id,
           array(
               select chunk.embedding operator(public.<=>) asked.vector
               from unnest(%s::text[]::public.vector[]) with ordinality as asked(vector, n)
               order by n
           ) as distances
    from experiment.document_chunks as chunk
    join unnest(%s::text[], %s::text[]) as edition(doc_code, version) using (doc_code, version)
    order by row_key collate "C", chunk_no
"""
_CLAUSES = """
    select row_key, chunk_no, doc_code, doc_name, clause, version, effective_date,
           security_level, content
    from experiment.document_chunks
    where row_key = any(%s)
    order by chunk_no
"""


@dataclass(frozen=True)
class _Piece:
    row_key: str
    chunk_no: int
    search_text: str
    # 읽는 글이 같으면 같다. 짧은 조는 항마다 조 전체를 읽는 글로 둔다.
    content_id: str
    # 찾을 말마다 하나. 작을수록 뜻이 가깝다.
    distances: list[float]


def find_clauses(
    conn: psycopg.Connection,
    texts: list[str],
    *,
    day: date,
    asker_role: AskerRole | None,
    include_previous: bool,
    limit: int,
) -> dict[str, CompanyDocument]:
    """조항 이름표마다 조항 하나. 먼저 찾은 것이 앞에 온다.

    볼 수 없는 문서와 시행 전인 판은 찾기 전에 뺀다.
    """
    editions = conn.execute(_EDITIONS, [day, 2 if include_previous else 1]).fetchall()
    if not editions:
        raise ValueError(f"{day}에 시행 중인 사내 문서가 DB에 없습니다.")
    readable = {
        (code, version): is_current
        for code, version, level, is_current in editions
        if can_read(asker_role, code, level)
    }
    if not readable:
        return {}

    codes, versions = map(list, zip(*readable, strict=True))
    vectors = [str(vector) for vector in embed_questions(texts)]
    with conn.cursor(row_factory=class_row(_Piece)) as cursor:
        pieces = cursor.execute(_PIECES, [vectors, codes, versions]).fetchall()
    found = _take_turns(_rank(pieces, texts), limit)
    proposals = {tuple(key.split("/")[:2]) for key in found if key.startswith(_PROPOSAL)}
    basics = {"/".join([*document, section]) for document in proposals for section in _BASICS}
    for piece in pieces:
        if piece.row_key in basics:
            found.setdefault(piece.row_key, set()).add(piece.chunk_no)
    return _read_clauses(conn, found, readable)


def _rank(pieces: list[_Piece], texts: list[str]) -> list[list[_Piece]]:
    """찾을 말마다 모든 조각을 맞는 순서로 세운다."""
    words = [Counter(_two_letters(piece.search_text)) for piece in pieces]
    rankings: list[list[_Piece]] = []
    for n, text in enumerate(texts):
        keyword = _keyword_scores(words, text)
        by_meaning = sorted(range(len(pieces)), key=lambda i: pieces[i].distances[n])
        by_keyword = sorted((i for i in keyword if keyword[i] > 0), key=lambda i: -keyword[i])
        score = [0.0] * len(pieces)
        for weight, order in ((1, by_meaning), (_KEYWORD_WEIGHT, by_keyword)):
            for rank, i in enumerate(order, start=1):
                score[i] += weight / (_RANK_OFFSET + rank)
        rankings.append([pieces[i] for i in sorted(by_meaning, key=lambda i: -score[i])])
    return rankings


def _two_letters(text: str) -> list[str]:
    """낱말을 두 글자씩 자른다. 조사가 붙어도("배너를") 앞부분("배너")이 겹친다."""
    return [
        word[i : i + 2]
        for word in re.findall(r"\w+", text.lower())
        for i in range(max(1, len(word) - 1))
    ]


def _keyword_scores(words: list[Counter[str]], text: str) -> dict[int, float]:
    """조각의 자리마다 BM25 점수. 겹치는 낱말이 없는 조각은 없다."""
    lengths = [count.total() for count in words]
    average = sum(lengths) / len(lengths)
    scores: dict[int, float] = {}
    for word in _two_letters(text):
        having = [i for i, count in enumerate(words) if word in count]
        rarity = math.log(1 + (len(words) - len(having) + 0.5) / (len(having) + 0.5))
        for i in having:
            times = words[i][word]
            damping = _REPEAT * (1 - _LENGTH + _LENGTH * lengths[i] / average)
            scores[i] = scores.get(i, 0) + rarity * times * (_REPEAT + 1) / (times + damping)
    return scores


def _take_turns(rankings: list[list[_Piece]], limit: int) -> dict[str, set[int]]:
    """찾을 말마다 1위부터 번갈아 limit자리를 채운다. 값은 찾은 조각의 번호다.

    읽는 글이 같은 항은 모두 주되 한 자리로 센다. 따로 세면 다른 조항이 밀린다.
    """
    found: dict[str, set[int]] = {}
    contents: set[str] = set()
    places = 0
    for piece in chain.from_iterable(zip(*rankings, strict=True)):
        if piece.row_key not in found and piece.content_id not in contents:
            if places == limit:
                break
            places += 1
        contents.add(piece.content_id)
        found.setdefault(piece.row_key, set()).add(piece.chunk_no)
    return found


def _read_clauses(
    conn: psycopg.Connection, found: dict[str, set[int]], readable: dict[tuple[str, str], bool]
) -> dict[str, CompanyDocument]:
    chosen: dict[str, list[dict[str, Any]]] = {key: [] for key in found}
    with conn.cursor(row_factory=dict_row) as cursor:
        for row in cursor.execute(_CLAUSES, [list(found)]):
            if row["chunk_no"] in found[row["row_key"]]:
                chosen[row["row_key"]].append(row)
    return {
        key: CompanyDocument(
            doc_name=rows[0]["doc_name"],
            clause=rows[0]["clause"],
            version=rows[0]["version"],
            effective_date=rows[0]["effective_date"],
            is_current=readable[rows[0]["doc_code"], rows[0]["version"]],
            security_level=rows[0]["security_level"],
            # 조가 짧으면 조각마다 조 전체가, 길면 그 조각만 들어 있다.
            content="\n".join(dict.fromkeys(row["content"] for row in rows)),
        )
        for key, rows in chosen.items()
    }
