"""지어낸 문서와 지어낸 벡터로 확인한다. 진짜 모델은 2.3GB라 여기서 부르지 않는다."""

from collections.abc import Callable
from datetime import date, datetime
from typing import Any, get_args

import psycopg
import pytest
from test_document_search import check_company_documents
from test_tool_result import check_tool_result

from operis.contracts.document_search import AskerRole, CompanyDocument
from operis.contracts.tool_result import KST, ToolResult
from operis.data_access.documents import search
from operis.data_access.documents.search import _Piece, _rank, _take_turns
from operis.data_access.operis_db.queue import QueueName
from operis.data_access.tools.documents import company_documents
from operis.worker import run

AS_OF = datetime(2027, 1, 28, 7, tzinfo=KST)
ROLES: list[AskerRole | None] = [*get_args(AskerRole), None]

Add = Callable[..., None]


def vector(closeness: float) -> list[float]:
    """찾을 말의 벡터 [1, 0, ...]과 가까운 정도를 정한 벡터. 1이면 같고 0이면 관계없다."""
    return [closeness, (1 - closeness**2) ** 0.5] + [0.0] * 1022


@pytest.fixture
def asked(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """모델에 넘어온 찾을 말. 벡터는 모두 같다."""
    texts: list[str] = []

    def embed_questions(each: list[str]) -> list[list[float]]:
        texts.extend(each)
        return [vector(1)] * len(each)

    monkeypatch.setattr(search, "embed_questions", embed_questions)
    return texts


@pytest.fixture
def add(changed: psycopg.Connection, asked: list[str]) -> Add:
    """빈 표에 조각을 하나씩 넣는다."""
    changed.execute("delete from experiment.document_chunks")

    def add_piece(row_key: str, closeness: float = 0.5, chunk_no: int = 1, **labels: Any) -> None:
        code, version, clause = row_key.split("/", 2)
        values = {
            "row_key": row_key,
            "chunk_no": chunk_no,
            "doc_code": code,
            "doc_name": "지어낸 문서",
            "clause": clause,
            "version": version,
            "effective_date": date(2026, 1, 1),
            "security_level": "일반",
            "search_text": "지어낸 글",
            "content": f"{row_key}의 글",
            "embedding": str(vector(closeness)),
        } | labels
        changed.execute(
            f"insert into experiment.document_chunks ({', '.join(values)})"  # pyright: ignore[reportArgumentType]
            f" values ({', '.join(['%s'] * len(values))})",
            list(values.values()),
        )

    return add_piece


def ask(
    *texts: str,
    as_of: datetime = AS_OF,
    role: AskerRole | None = "promo_marketer",
    question: str | None = None,
    **params: Any,
) -> ToolResult:
    given: dict[str, Any] = {"search_texts": list(texts)} | params
    return company_documents("offset", as_of, 1, given, asker_role=role, question=question)


def keys(result: ToolResult) -> list[str]:
    check_company_documents(result)
    return [row.row_key for row in result.rows]


def documents(result: ToolResult) -> dict[str, CompanyDocument]:
    check_company_documents(result)
    return {row.row_key: CompanyDocument.model_validate(row.values) for row in result.rows}


def piece(row_key: str, distance: float = 0, text: str = "", chunk_no: int = 1) -> _Piece:
    return _Piece(row_key, chunk_no, text, f"{row_key}의 글 {chunk_no}", [distance])


def test_keyword_breaks_near_ties_but_meaning_weighs_more() -> None:
    pieces = [
        piece("가까움", 0.1, "할인율을 정한다"),
        piece("조금 멂", 0.2, "배너를 바꾼다"),
        *(piece(f"멂{n}", 0.5 + n / 100, "정산을 한다") for n in range(30)),
        piece("아주 멂", 0.9, "배너"),
    ]
    [ranked] = _rank(pieces, ["배너 바꾸기"])
    names = [each.row_key for each in ranked]
    # 낱말이 겹친 것이 한 자리 앞선 것은 이기지만, 뜻이 아주 먼 것은 낱말이 같아도 앞서지 못한다.
    assert names[:2] == ["조금 멂", "가까움"]
    assert names.index("아주 멂") > 2


def test_word_with_a_particle_still_matches() -> None:
    [ranked] = _rank([piece("정산", 0, "정산을"), piece("배너", 0, "배너를")], ["배너"])
    assert ranked[0].row_key == "배너"


def test_each_text_takes_its_turn_from_its_first() -> None:
    a, b, c, d = (piece(name) for name in "abcd")
    # c와 d는 한 가지 말에서만 앞이다. 점수를 더하면 두 말에서 모두 중간인 b에 밀린다.
    assert list(_take_turns([[c, b, a, d], [d, b, a, c]], limit=2)) == ["c", "d"]
    assert list(_take_turns([[a, b, c, d], [a, c, b, d]], limit=3)) == ["a", "b", "c"]


def test_pieces_of_one_clause_count_once() -> None:
    ranking = [piece("a"), piece("a", chunk_no=3), piece("b"), piece("a", chunk_no=2), piece("c")]
    assert _take_turns([ranking], limit=2) == {"a": {1, 2, 3}, "b": {1}}


def test_paragraphs_with_the_same_text_take_one_place(add: Add) -> None:
    for n, closeness in ((1, 0.9), (2, 0.8), (3, 0.3)):
        add(f"POL-A/v1.0/7/{n}", closeness, content="짧은 조 전체")
    # 글이 같아도 문서나 판이 다르면 다른 근거다.
    add("POL-B/v1.0/7/1", 0.7, content="짧은 조 전체")
    add("POL-A/v1.1/7/1", 0.6, content="짧은 조 전체", effective_date=date(2027, 1, 1))
    for n in range(4):
        add(f"SOP-01/v1.0/{n}", 0.5 - n / 100)

    found = keys(ask("전결", include_previous=True))
    # 찾은 항은 근거로 적을 수 있게 모두 준다. 자리가 찬 뒤의 항은 넣지 않는다.
    assert found == [
        "POL-A/v1.0/7/1",
        "POL-A/v1.0/7/2",
        "POL-B/v1.0/7/1",
        "POL-A/v1.1/7/1",
        "SOP-01/v1.0/0",
        "SOP-01/v1.0/1",
    ]


@pytest.mark.parametrize(
    "params",
    [
        {"search_texts": []},
        {"search_texts": ["하나", " "]},
        {"search_texts": ["하나", "둘", "셋", "넷"]},
        {"search_texts": "배너"},
        {"include_previous": True},
        {"search_texts": ["하나"], "include_previous": "예"},
        {"search_texts": ["하나"], "asker_role": "promo_marketer"},
    ],
    ids=["없음", "빈 글", "넷", "목록이 아님", "칸이 빠짐", "참거짓이 아님", "직무를 넣음"],
)
def test_wrong_input_says_what_to_fix(params: dict[str, Any]) -> None:
    result = company_documents("offset", AS_OF, 1, params, asker_role=None, question=None)
    check_tool_result(result)
    assert (result.status, result.rows) == ("invalid_input", [])
    assert "1개에서 3개" in (result.next_action or "")
    assert result.conditions["asker_role"] is None


def test_one_text_gives_five_and_split_question_gives_ten(add: Add, asked: list[str]) -> None:
    for n in range(12):
        add(f"SOP-01/v1.0/{n}", 0.9 - n / 100)

    one = ask("배너", question="지금 배너를 바꿔도 돼?")
    assert keys(one) == [f"SOP-01/v1.0/{n}" for n in range(5)]
    assert asked == ["배너"]

    asked.clear()
    split = ask("결재", "절차", question="지금 배너를 바꿔도 돼?")
    assert keys(split) == [f"SOP-01/v1.0/{n}" for n in range(10)]
    assert asked == ["결재", "절차", "지금 배너를 바꿔도 돼?"]
    # AI가 넣은 말만 조건에 남는다. 원래 질문은 코드가 넣었다.
    assert split.conditions["search_texts"] == ["결재", "절차"]

    asked.clear()
    assert len(keys(ask("결재", "절차", role=None))) == 10
    assert asked == ["결재", "절차"]


def test_hidden_documents_do_not_take_a_place(add: Add) -> None:
    add("POL-COMMISSION/v1.2/1", 1, security_level="대외비")
    add("TERMS-BRD-001/2/CTR-1", 0.9, security_level="대외비")
    add("POL-PROMO/v1.5/8", 0.8, security_level="대외비")
    for n in range(5):
        add(f"SOP-01/v1.0/{n}", 0.5 - n / 100)

    found = {role: keys(ask("수수료율", role=role)) for role in ROLES}
    everyone = ["POL-PROMO/v1.5/8", *(f"SOP-01/v1.0/{n}" for n in range(4))]
    assert found["marketing_lead"] == found[None] == everyone
    marketers = ["TERMS-BRD-001/2/CTR-1", *everyone[:4]]
    assert found["promo_marketer"] == found["next_promo_owner"] == marketers


def test_edition_follows_the_korean_date(add: Add) -> None:
    for version, day in (("v1.3", 10), ("v1.4", 15), ("v1.5", 21)):
        add(f"POL-PRIVACY/{version}/1", effective_date=date(2027, 1, day))

    day_before = datetime(2027, 1, 20, 23, 59, tzinfo=KST)
    assert keys(ask("개인정보", as_of=day_before)) == ["POL-PRIVACY/v1.4/1"]
    assert keys(ask("개인정보", as_of=datetime(2027, 1, 21, tzinfo=KST))) == ["POL-PRIVACY/v1.5/1"]

    both = documents(ask("개인정보", include_previous=True))
    assert {key: document.is_current for key, document in both.items()} == {
        "POL-PRIVACY/v1.4/1": False,
        "POL-PRIVACY/v1.5/1": True,
    }


def test_clause_with_many_pieces_is_one_row(add: Add) -> None:
    for number, closeness in ((1, 0.7), (2, 0.9), (3, 0.1)):
        add("POL-A/v1.0/7/2", closeness, number, clause="제7조", content=f"조각 {number}")
    for number in (1, 2):
        add("POL-A/v1.0/8/1", 0.8, number, clause="제8조", content="짧은 조 전체")
    for n in range(3):
        add(f"SOP-01/v1.0/{n}", 0.6)
    add("SOP-01/v1.0/9", 0.5)

    found = documents(ask("전결"))
    assert len(found) == 5
    # 조각은 찾은 순서가 아니라 문서의 순서대로 잇고, 찾지 않은 조각은 넣지 않는다.
    assert found["POL-A/v1.0/7/2"].content == "조각 1\n조각 2"
    assert found["POL-A/v1.0/7/2"].clause == "제7조"
    assert found["POL-A/v1.0/8/1"].content == "짧은 조 전체"


def test_proposal_brings_its_overview_and_discounts(add: Add) -> None:
    for section, closeness in (("1", 0.1), ("2", 0.2), ("7", 0.9), ("8", 0.15)):
        add(f"MK-1/2027.01.19/{section}", closeness, security_level="대외비")
    add("MK-1/2027.01.19/2", 0.1, 2, security_level="대외비", content="할인 표의 둘째 줄")
    add("MK-2/2027.01.19/1", 0.1, security_level="대외비")
    for n in range(4):
        add(f"SOP-01/v1.0/{n}", 0.8 - n / 100)

    found = documents(ask("사전 검토"))
    five = ["MK-1/2027.01.19/7", *(f"SOP-01/v1.0/{n}" for n in range(4))]
    assert list(found) == [*five, "MK-1/2027.01.19/1", "MK-1/2027.01.19/2"]
    assert found["MK-1/2027.01.19/2"].content == "MK-1/2027.01.19/2의 글\n할인 표의 둘째 줄"


def test_nothing_readable_is_not_found(add: Add) -> None:
    add("POL-COMMISSION/v1.2/1", security_level="대외비")
    assert keys(ask("수수료율")) == []


def test_database_without_documents_is_a_failure(add: Add) -> None:
    add("SOP-01/v1.0/1", effective_date=date(2027, 1, 29))
    result = ask("배너")
    check_tool_result(result)
    assert (result.status, result.rows) == ("query_failed", [])


def test_reader_account_can_search(add: Add, changed: psycopg.Connection) -> None:
    add("SOP-01/v1.0/1")
    changed.execute("set local role operis_reader")
    assert keys(ask("배너")) == ["SOP-01/v1.0/1"]


@pytest.mark.parametrize(("queue", "steps"), [("ai", ["모델", "ai"]), ("check", ["check"])])
def test_only_ai_worker_loads_the_model_first(
    queue: QueueName, steps: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    done: list[str] = []

    async def run_worker(name: QueueName) -> None:
        done.append(name)

    monkeypatch.setattr(run, "load_model", lambda: done.append("모델"))
    monkeypatch.setattr(run, "run_worker", run_worker)
    run.main(queue)
    assert done == steps


def test_ai_worker_starts_without_the_model(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    started: list[QueueName] = []

    async def run_worker(name: QueueName) -> None:
        started.append(name)

    def no_model() -> None:
        raise OSError("내려받지 못함")

    monkeypatch.setattr(run, "load_model", no_model)
    monkeypatch.setattr(run, "run_worker", run_worker)
    run.main("ai")
    assert started == ["ai"]
    assert "문서 검색 모델을 불러오지 못함" in caplog.text
