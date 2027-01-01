"""AI를 부른 기록을 저장한다. 칸은 docs/evaluation/run-log.md 1절."""

import psycopg
from psycopg.types.json import Jsonb
from pydantic import JsonValue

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
    """conn은 autocommit이어야 한다. 실행이 실패해 되돌려도 기록은 남아야 한다."""
    response = record.response_body
    conn.execute(
        _INSERT,
        record.model_dump()
        | {
            "request_body": Jsonb(_storable(record.request_body)),
            "response_body": None if response is None else Jsonb(_storable(response)),
        },
    )


def _storable(value: JsonValue) -> JsonValue:
    """jsonb가 받지 않는 글자(NUL, 짝이 없는 surrogate)를 바꿔 저장이 실패하지 않게 한다."""
    match value:
        case str():
            return value.replace("\0", "").encode(errors="replace").decode()
        case list():
            return [_storable(each) for each in value]
        case dict():
            return {str(_storable(key)): _storable(each) for key, each in value.items()}
        case _:
            return value
