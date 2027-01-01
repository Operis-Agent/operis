"""도구가 함께 쓰는 것. 조건을 읽고, 조회하지 못하면 이유를 담은 결과를 준다(tools.md 2, 4절)."""

import logging
import re
from collections.abc import Callable, Mapping
from datetime import datetime
from typing import get_args

import psycopg
from pydantic import JsonValue, ValidationError

from operis.contracts.tool_result import (
    EntryPath,
    ProductConditions,
    ProductGroup,
    QueryStatus,
    ToolResult,
)
from operis.data_access.posong.connection import Scenario, read_posong
from operis.data_access.posong.experiment_days import ExperimentDay
from operis.data_access.posong.products import Product

logger = logging.getLogger(__name__)

MAX_PRODUCTS = 10  # 한 목록에 보여 주는 상품

_NO_AS_OF = "기준 시각이 없어 지금은 어떤 자료도 조회할 수 없습니다."
_DENIED = (
    "이 자료는 읽을 권한이 없습니다. 다시 조회해도 같습니다. "
    "'미확인 · 권한 없음'으로 두고 다른 자료로 계속하세요."
)
_FAILED = (
    "두 번 시도했지만 조회하지 못했습니다. 그런 일이 없었다는 뜻이 아닙니다. "
    "'미확인 · 조회 실패'로 두고 다른 자료로 계속하세요."
)


class InvalidInput(Exception):
    """AI가 조건을 고쳐 다시 부르면 되는 잘못. 글이 그대로 next_action이 된다."""


def run_tool(
    read: Callable[[psycopg.Connection, ProductConditions], ToolResult],
    *,
    allowed: tuple[str, ...],
    products_required: bool = False,
    scenario: Scenario,
    as_of: datetime | None,
    query_no: int,
    params: Mapping[str, JsonValue],
) -> ToolResult:
    """상품과 날짜로 좁히는 도구를 실행한다.

    allowed는 이 도구가 받는 조건의 이름이고, products_required면 상품을 골라야 조회한다.
    """
    return run_query(
        lambda: _read_conditions(params, allowed, products_required),
        read,
        scenario=scenario,
        as_of=as_of,
        query_no=query_no,
        failed_conditions=_valid_conditions(params, allowed),
    )


def run_query[C](
    read_conditions: Callable[[], C],
    read: Callable[[psycopg.Connection, C], ToolResult],
    *,
    scenario: Scenario,
    as_of: datetime | None,
    query_no: int,
    failed_conditions: dict[str, JsonValue],
) -> ToolResult:
    """read를 많아야 두 번 실행한다. 실패는 예외가 아니라 결과의 상태로 돌려준다.

    failed_conditions는 실패한 결과에 적을 조건이다.
    """

    def failed(status: QueryStatus, next_action: str) -> ToolResult:
        return ToolResult(
            query_no=query_no,
            status=status,
            rows=[],
            product_names=None,
            shared_by_both=None,
            conditions=failed_conditions,
            as_of=as_of,
            sources=[],
            gaps=None,
            next_action=next_action,
        )

    if as_of is None:
        return failed("query_failed", _NO_AS_OF)
    for _ in range(2):
        try:
            conditions = read_conditions()
            with read_posong(scenario, as_of) as conn:
                # shortcut: 도구가 아니라 SQL 하나에 5초다. 넘기는 도구가 생기면 남은 시간을 나눈다.
                conn.execute("set local statement_timeout = '5s'")
                return read(conn, conditions)
        except InvalidInput as error:
            return failed("invalid_input", str(error))
        except psycopg.errors.InsufficientPrivilege:
            logger.exception("도구가 읽을 권한이 없음")
            return failed("permission_denied", _DENIED)
        except Exception:
            logger.exception("도구 조회 실패")
    return failed("query_failed", _FAILED)


def _valid_conditions(
    params: Mapping[str, JsonValue], allowed: tuple[str, ...]
) -> dict[str, JsonValue]:
    """실패한 결과에 적을 조건. 고객 번호를 넣었어도 다시 나가지 않게 틀린 값은 비운다(P-72)."""
    given = {name: params.get(name) for name in allowed}
    try:
        ProductConditions.model_validate(given)
    except ValidationError as error:
        given |= {str(detail["loc"][0]): None for detail in error.errors()}
    if isinstance(codes := given.get("product_codes"), list):
        given["product_codes"] = [code for code in codes if str(code).startswith("PRD-")]
    # 사이즈는 M, FREE, 270처럼 짧다.
    if not re.fullmatch(r"[A-Z0-9]{1,4}", str(given.get("size_code"))):
        given["size_code"] = None
    return dict.fromkeys(ProductConditions.model_fields) | given


def _read_conditions(
    params: Mapping[str, JsonValue], allowed: tuple[str, ...], products_required: bool
) -> ProductConditions:
    # 모르는 칸을 무시하면, 좁혀지지 않은 값을 AI가 좁힌 값으로 읽는다.
    if any(value is not None and name not in allowed for name, value in params.items()):
        raise InvalidInput(
            f"이 도구에는 {', '.join(allowed)}만 넣을 수 있습니다. 나머지를 빼고 다시 조회하세요."
        )
    try:
        conditions = ProductConditions.model_validate(params)
    except ValidationError as error:
        names = dict.fromkeys(str(detail["loc"][0]) for detail in error.errors())
        paths = f"유입 경로는 {', '.join(get_args(EntryPath))} 가운데 하나, "
        sizes = "사이즈는 M처럼 하나만, "
        raise InvalidInput(
            f"{', '.join(names)} 칸이 빠졌거나 틀렸습니다. 상품 묶음은 "
            f"{', '.join(get_args(ProductGroup))} 가운데 하나, 상품 번호는 목록, "
            f"{paths if 'entry_path' in allowed else ''}"
            f"{sizes if 'size_code' in allowed else ''}날짜는 2027-01-21처럼 넣으세요."
        ) from error
    if conditions.product_group is not None and conditions.product_codes is not None:
        raise InvalidInput("product_group과 product_codes 가운데 하나만 넣어 다시 조회하세요.")
    if products_required and conditions.product_group is None and conditions.product_codes is None:
        raise InvalidInput(
            "product_group과 product_codes 가운데 하나를 반드시 넣어 다시 조회하세요."
        )
    if conditions.product_codes == []:
        raise InvalidInput("product_codes에 상품 번호를 하나 이상 넣어 다시 조회하세요.")
    if conditions.period_from > conditions.period_to:
        raise InvalidInput("시작일이 끝일보다 늦습니다. 날짜를 바로잡아 다시 조회하세요.")
    if conditions.product_codes is None:
        return conditions
    return conditions.model_copy(
        update={"product_codes": list(dict.fromkeys(conditions.product_codes))}
    )


def asked_days(
    days: list[ExperimentDay], conditions: ProductConditions, subject: str
) -> list[ExperimentDay]:
    """실험 기간 가운데 물은 날. subject는 안내의 주어("결제액은")다."""
    if not days:
        raise ValueError("승인된 실험이 아닙니다.")
    first, last = days[0].day, days[-1].day
    if conditions.period_from < first or conditions.period_to > last:
        raise InvalidInput(f"실험 기간인 {first}부터 {last}까지의 날짜로 다시 조회하세요.")
    asked = [day for day in days if conditions.period_from <= day.day <= conditions.period_to]
    if not asked[-1].closed:
        closed = [day.day for day in days if day.closed]
        raise InvalidInput(
            f"{conditions.period_to}의 {subject} 아직 조회할 수 없습니다. "
            + (f"끝일을 {closed[-1]}까지로 넣어 다시 조회하세요." if closed else "")
        )
    return asked


def choose_products(products: list[Product], conditions: ProductConditions) -> list[Product]:
    """조건에 맞는 상품. 묶음과 번호를 모두 비웠으면 전체다."""
    if conditions.product_codes is not None:
        by_code = {product.code: product for product in products}
        if unknown := [code for code in conditions.product_codes if code not in by_code]:
            named = ", ".join(f"`{code}`" for code in unknown if code.startswith("PRD-"))
            raise InvalidInput(
                f"{named or '넣은 번호'}는 없는 상품입니다. 번호를 확인해 다시 조회하세요."
            )
        return [by_code[code] for code in conditions.product_codes]

    group = conditions.product_group
    if group == "non_promo":
        chosen = [product for product in products if product.role != "promo"]
    else:
        chosen = [product for product in products if group in (None, product.role)]
    if not chosen:
        raise InvalidInput("이번 행사에는 그 묶음의 상품이 없습니다. 다른 묶음으로 조회하세요.")
    return chosen
