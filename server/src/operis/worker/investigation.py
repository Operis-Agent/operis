"""조사 하나를 실행하고 저장한다. 순서는 docs/investigation/flow.md 2절.

점검을 저장한 날의 조사를 하나 돌린다.
  python -m operis.worker.investigation offset 1 2027-01-27
"""

import logging
import os
import sys
from datetime import date, datetime
from functools import partial
from typing import get_args

from sqlalchemy.orm import Session

from operis.agent.investigation.flow import investigate
from operis.agent.llm.client import LlmClient
from operis.contracts.investigation_request import InvestigationRequest
from operis.contracts.investigation_result import FAILED
from operis.data_access.operis_db.calls import save_call
from operis.data_access.operis_db.investigations import (
    finish_investigation,
    read_start,
    save_query,
    start_investigation,
)
from operis.data_access.operis_db.orm import operis_session
from operis.data_access.operis_db.runs import finish_run, start_run
from operis.data_access.posong.connection import Scenario

logger = logging.getLogger(__name__)


def refuse_real_ai() -> None:
    """검사받지 않은 AI의 글을 저장하지 않게 한다. 답변 검사를 붙이면 지운다."""
    if not os.environ.get("LLM_FAKE_ANSWERS"):
        raise RuntimeError("답변 검사가 없어 진짜 AI로 조사하지 않는다. LLM_FAKE_ANSWERS를 넣는다")


def run_investigation(
    session: Session,
    scenario: Scenario,
    request: InvestigationRequest,
    *,
    job_id: int | None = None,
    queued_at: datetime | None = None,
) -> int | None:
    """저장한 조사의 번호를 준다. 점검이 없거나 집계 문제인 날이면 조사하지 않고 None을 준다."""
    refuse_real_ai()
    investigation_id = start_investigation(session, request, job_id)
    if investigation_id is None:
        logger.info("조사할 점검이 없음: 실험 %s, %s", request.experiment_id, request.target_date)
        return None

    run_id: int | None = None
    try:
        start = read_start(session, investigation_id)
        run_id = start_run(
            session,
            job="investigation",
            as_of=start.as_of,
            experiment_id=request.experiment_id,
            job_id=job_id,
            queued_at=queued_at,
            investigation_id=investigation_id,
        )
        result = investigate(
            scenario,
            start,
            run_id=run_id,
            call=LlmClient.from_settings(run_id, partial(save_call, session)).call,
            save_query=partial(save_query, session, investigation_id),
        )
        saved = finish_investigation(session, investigation_id, result)
    except Exception:
        # 닫지 않으면 '진행 중'으로 남아 새 조사를 부탁할 수 없다.
        finish_investigation(session, investigation_id, FAILED)
        if run_id is not None:
            finish_run(session, run_id, result="failed", investigation_id=investigation_id)
        raise
    done = saved and result.stop_reason != "failed"
    finish_run(
        session, run_id, result="done" if done else "failed", investigation_id=investigation_id
    )
    return investigation_id


def main() -> None:
    if len(sys.argv) != 4 or sys.argv[1] not in get_args(Scenario):
        sys.exit("사용법: python -m operis.worker.investigation 상황 실험번호 점검한날")
    scenario: Scenario = sys.argv[1]  # type: ignore[assignment]
    request = InvestigationRequest(
        experiment_id=int(sys.argv[2]),
        target_date=date.fromisoformat(sys.argv[3]),
        request_text=None,
        requested_by=None,
        conversation_id=None,
    )
    logging.basicConfig(level=logging.INFO)
    with operis_session(scenario) as session:
        investigation_id = run_investigation(session, scenario, request)
    print("조사하지 않음" if investigation_id is None else f"조사 {investigation_id}번을 저장함")


if __name__ == "__main__":
    main()
