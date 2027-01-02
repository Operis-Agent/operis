from datetime import UTC, datetime, timedelta

import pytest

from operis.rules.investigation_state import Attempt, pick_attempt

NOW = datetime(2027, 1, 2, 9, tzinfo=UTC)
RECENT, OLD = NOW - timedelta(minutes=119), NOW - timedelta(hours=2)

DONE = Attempt(1, 11, "done", OLD)
FAILED = Attempt(2, 12, "failed", RECENT)
RUNNING = Attempt(3, 13, None, RECENT)
STUCK = Attempt(4, 14, None, OLD)
QUEUED = Attempt(None, 15, None, RECENT)


@pytest.mark.parametrize(
    ("attempts", "expected"),
    [
        ([], ("failed", None)),
        ([RUNNING], ("running", RUNNING)),
        ([QUEUED], ("running", QUEUED)),
        ([STUCK], ("failed", STUCK)),
        ([RUNNING, FAILED], ("failed", FAILED)),
        ([FAILED, RUNNING], ("running", RUNNING)),
        # 끝난 결과가 있으면 그 뒤의 조사가 실패하거나 돌고 있어도 보여 준다.
        ([DONE, FAILED], ("done", DONE)),
        ([DONE, RUNNING], ("done", DONE)),
        ([Attempt(5, None, None, None)], ("failed", Attempt(5, None, None, None))),
    ],
)
def test_state_shown_for_a_check(
    attempts: list[Attempt], expected: tuple[str, Attempt | None]
) -> None:
    assert pick_attempt(attempts, NOW) == expected
