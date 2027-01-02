"""알림의 조사 자리에 보일 상태. 규칙은 docs/data-dashboard/daily-check.md 4절."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

InvestigationState = Literal["running", "done", "failed"]

_WAIT = timedelta(hours=2)


@dataclass(frozen=True)
class Attempt:
    """그 점검의 조사 하나. 아직 시작하지 않은 queue의 작업이면 investigation_id가 None이다."""

    investigation_id: int | None
    job_id: int | None
    outcome: Literal["done", "failed"] | None  # 끝나지 않았으면 None
    queued_at: datetime | None  # 실제 시각


def pick_attempt(
    attempts: list[Attempt], now: datetime
) -> tuple[InvestigationState, Attempt | None]:
    """보일 상태와 그 조사. attempts는 만든 순서이고, now는 시연 속 시각이 아니라 실제 시각이다."""
    done = [each for each in attempts if each.outcome == "done"]
    if done:
        return "done", done[-1]
    if not attempts:
        return "failed", None
    last = attempts[-1]
    waiting = last.queued_at is not None and now - last.queued_at < _WAIT
    return ("running" if last.outcome is None and waiting else "failed"), last
