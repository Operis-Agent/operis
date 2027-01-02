"""모든 API가 지킬 것. docs/infra-api/api.md 1절."""

import logging
from collections.abc import Iterator
from datetime import date, datetime, time
from typing import Annotated, Any

from fastapi import Depends, FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session
from starlette.exceptions import HTTPException

from operis.contracts.tool_result import KST
from operis.data_access.operis_db.orm import operis_session
from operis.data_access.posong.connection import Scenario

logger = logging.getLogger(__name__)

_MESSAGES = {
    404: ("not_found", "찾을 수 없습니다."),
    405: ("not_allowed", "할 수 없는 요청입니다."),
}


class FieldProblem(BaseModel):
    name: str
    reason: str


class Problem(BaseModel):
    """오류의 답. code는 화면이 가려 쓰는 이름이고, message는 마케터에게 보여 줄 말이다."""

    code: str
    message: str
    fields: list[FieldProblem]


def view_session(
    scenario: Scenario = "offset",
    day: Annotated[
        date | None, Query(alias="date", description="보는 날짜. 그날 오전 9시의 화면이다.")
    ] = None,
) -> Iterator[Session]:
    """고른 상황의 DB를 고른 날짜의 기준 시각으로 읽는 세션. 날짜가 없으면 시연 시계를 쓴다."""
    as_of = None if day is None else datetime.combine(day, time(9), KST)
    with operis_session(scenario, as_of) as session:
        yield session


ViewSession = Annotated[Session, Depends(view_session)]


def add_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(HTTPException)
    def known(_: Request, error: HTTPException) -> JSONResponse:
        code, message = _MESSAGES.get(error.status_code, ("error", "요청을 처리할 수 없습니다."))
        return _problem(error.status_code, Problem(code=code, message=message, fields=[]))

    @app.exception_handler(RequestValidationError)
    def invalid(_: Request, error: RequestValidationError) -> JSONResponse:
        fields = [
            FieldProblem(name=str(each["loc"][-1]), reason=_reason(each)) for each in error.errors()
        ]
        problem = Problem(code="invalid_input", message="넣은 값을 확인해 주세요.", fields=fields)
        return _problem(422, problem)

    @app.exception_handler(Exception)
    def unknown(_: Request, error: Exception) -> JSONResponse:
        # 자세한 내용은 기록에만 남긴다. 오류는 Starlette이 이어서 로그에 적는다.
        logger.error("API 오류: %s", type(error).__name__)
        message = "잠시 뒤 다시 시도해 주세요."
        return _problem(500, Problem(code="server_error", message=message, fields=[]))


def _reason(detail: dict[str, Any]) -> str:
    match detail["type"]:
        case "missing":
            return "빠졌습니다."
        case "literal_error":
            return f"{detail['ctx']['expected'].replace(' or ', ', ')} 가운데 하나여야 합니다."
        case kind if kind.startswith("date"):
            return "2027-01-28처럼 적어야 합니다."
        case _:
            return "값이 틀렸습니다."


def _problem(status: int, problem: Problem) -> JSONResponse:
    return JSONResponse(problem.model_dump(), status_code=status)
