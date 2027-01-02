"""조사가 고를 수 있는 도구. 대안 상품은 원인을 가르는 자료가 아니라 여기에 없다."""

from collections.abc import Callable, Mapping
from datetime import datetime

from pydantic import JsonValue

from operis.contracts.tool_result import ToolResult

# agent는 저장소를 부르지 못하므로 상황 이름도 도구에서 가져온다.
from operis.data_access.tools._run import Scenario
from operis.data_access.tools.other_promotions import other_promotions
from operis.data_access.tools.past_cases import past_cases
from operis.data_access.tools.price_changes import price_changes
from operis.data_access.tools.product_sales import product_sales
from operis.data_access.tools.product_views import product_views
from operis.data_access.tools.stock import stock

type Params = Mapping[str, JsonValue]
type Tool = Callable[[Scenario, datetime, int, int, Params], ToolResult]


def _past_cases(
    scenario: Scenario, as_of: datetime, experiment_id: int, query_no: int, _: Params
) -> ToolResult:
    return past_cases(scenario, as_of, experiment_id, query_no)


__all__ = ["TOOLS", "Scenario"]

TOOLS: dict[str, Tool] = {
    "product_views": product_views,
    "product_sales": product_sales,
    "stock": stock,
    "price_changes": price_changes,
    "other_promotions": other_promotions,
    "past_cases": _past_cases,
}
