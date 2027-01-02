"""AI를 부른 기록을 저장한다. 칸은 docs/evaluation/run-log.md 1절."""

from typing import Any

from sqlalchemy.orm import Mapped, Session, mapped_column

from operis.contracts.run_log import CallRecord
from operis.data_access.operis_db.orm import Base


class Call(Base):
    __tablename__ = "calls"

    run_id: Mapped[int] = mapped_column(primary_key=True)
    seq_no: Mapped[int] = mapped_column(primary_key=True)
    step: Mapped[str]
    task: Mapped[str]
    model: Mapped[str]
    prompt_name: Mapped[str]
    prompt_version: Mapped[str]
    tokens_in: Mapped[int | None]
    tokens_out: Mapped[int | None]
    latency_ms: Mapped[int]
    status: Mapped[str]
    request_body: Mapped[dict[str, Any]]
    response_body: Mapped[dict[str, Any] | None]


def save_call(session: Session, record: CallRecord) -> None:
    """바로 commit한다. 실행이 실패해도 기록은 남아야 하므로 기록만 저장하는 세션을 넘긴다."""
    with session.begin():
        session.add(Call(**record.model_dump()))
