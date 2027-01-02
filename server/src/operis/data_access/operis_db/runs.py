"""AI가 작업을 한 번 처리한 기록. 칸은 docs/evaluation/run-log.md 1절."""

from datetime import datetime
from typing import Literal

from sqlalchemy import func, update
from sqlalchemy.orm import Mapped, Session, mapped_column

from operis.data_access.operis_db.orm import Base

Job = Literal["investigation", "chat", "experiment_plan", "record_draft", "auto_scoring"]


class Run(Base):
    __tablename__ = "runs"

    run_id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int | None]
    investigation_id: Mapped[int | None]
    experiment_id: Mapped[int | None]
    job: Mapped[str]
    as_of: Mapped[datetime]
    queued_at: Mapped[datetime | None]
    started_at: Mapped[datetime | None]
    ended_at: Mapped[datetime | None]
    result: Mapped[str | None]


def start_run(
    session: Session,
    *,
    job: Job,
    as_of: datetime,
    experiment_id: int | None,
    job_id: int | None,
    queued_at: datetime | None,
    investigation_id: int | None = None,
) -> int:
    """as_of는 시연 속 시각이고, 나머지 시각은 걸린 시간을 재는 실제 시각이다."""
    run = Run(
        job=job,
        as_of=as_of,
        experiment_id=experiment_id,
        job_id=job_id,
        queued_at=queued_at,
        investigation_id=investigation_id,
        started_at=func.clock_timestamp(),
    )
    with session.begin():
        session.add(run)
        session.flush()
        return run.run_id


def finish_run(
    session: Session,
    run_id: int,
    *,
    result: Literal["done", "failed"],
    investigation_id: int | None,
) -> None:
    """이미 끝난 실행은 바꾸지 않는다."""
    with session.begin():
        session.execute(
            update(Run)
            .where(Run.run_id == run_id, Run.ended_at.is_(None))
            .values(
                result=result, investigation_id=investigation_id, ended_at=func.clock_timestamp()
            )
        )
