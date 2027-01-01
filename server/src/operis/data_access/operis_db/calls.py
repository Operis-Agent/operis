"""AI를 부른 기록을 저장한다. 칸은 docs/evaluation/run-log.md 1절."""

import psycopg
from psycopg.types.json import Jsonb

from operis.contracts.run_log import CallRecord

_INSERT = """
insert into experiment.calls
    (run_id, seq_no, step, task, model, prompt_name, prompt_version,
     tokens_in, tokens_out, latency_ms, status, request_body, response_body)
values
    (%(run_id)s, %(seq_no)s, %(step)s, %(task)s, %(model)s, %(prompt_name)s, %(prompt_version)s,
     %(tokens_in)s, %(tokens_out)s, %(latency_ms)s, %(status)s, %(request_body)s,
     %(response_body)s)
"""


def save_call(conn: psycopg.Connection, record: CallRecord) -> None:
    """실행이 실패해도 기록은 남아야 하므로, 결과를 저장하는 트랜잭션과 묶지 않는다."""
    response = record.response_body
    conn.execute(
        _INSERT,
        record.model_dump()
        | {
            "request_body": Jsonb(record.request_body),
            "response_body": None if response is None else Jsonb(response),
        },
    )
