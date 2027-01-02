"""조사를 AI queue에 넣는다. 규칙은 docs/data-dashboard/daily-check.md 5절."""

from datetime import datetime

from procrastinate import App
from procrastinate.exceptions import AlreadyEnqueued
from sqlalchemy import text
from sqlalchemy.orm import Session

from operis.contracts.investigation_request import InvestigationRequest

INVESTIGATION_TASK = "investigation"


def enqueue_investigation(app: App, request: InvestigationRequest) -> int | None:
    """넣은 작업의 번호를 준다. 같은 날의 조사가 이미 기다리거나 돌고 있으면 넣지 않고 None이다.

    작업이 받는 값은 InvestigationRequest의 칸 그대로다. app은 open()으로 열어 둔 것이다.
    """
    # 같은 실험의 조사는 넣은 순서대로 하나씩 돈다. 뒤의 조사가 앞 조사의 의문을 이어받는다.
    lock = f"investigation:{request.experiment_id}"
    values = request.model_dump(mode="json")
    for job in app.job_manager.list_jobs(lock=lock):
        same_day = job.task_kwargs.get("target_date") == values["target_date"]
        if same_day and job.status in ("todo", "doing"):
            return None
    task = app.configure_task(
        INVESTIGATION_TASK,
        queue="ai",
        lock=lock,
        queueing_lock=f"{lock}:{values['target_date']}",
    )
    try:
        return task.defer(**values)
    except AlreadyEnqueued:
        # 위에서 본 뒤에 다른 곳에서 먼저 넣었다.
        return None


def queued_at(session: Session, job_id: int) -> datetime | None:
    """작업을 queue에 넣은 실제 시각. 라이브러리가 남긴 기록에서 읽는다."""
    with session.begin():
        return session.scalar(
            text(
                "select min(at) from experiment.procrastinate_events"
                " where job_id = :job_id and type = 'deferred'"
            ),
            {"job_id": job_id},
        )
