"""AI에게 보낼 형식을 만들고, 돌아온 글을 그 형식으로 읽는다."""

import json
import math
from copy import deepcopy
from typing import Any

from jsonschema import Draft202012Validator, ValidationError
from pydantic import BaseModel, JsonValue

from operis.contracts.document_search import DocumentConditions
from operis.contracts.llm_call import LlmRequest, ToolCall
from operis.contracts.tool_result import ProductConditions


def _params(model: type[BaseModel], *names: str) -> dict[str, JsonValue]:
    """계약의 조건 가운데 AI가 넣을 수 있는 칸만 고른 형식.

    쓰지 않는 칸도 null로 적게 해, AI가 칸마다 넣을지 정하게 한다.
    """
    schema = model.model_json_schema()
    return {
        "type": "object",
        "properties": {name: schema["properties"][name] for name in names},
        "required": list(names),
        "additionalProperties": False,
    }


_PRODUCT = ("product_group", "product_codes", "period_from", "period_to")

# 도구마다 AI가 넣을 조건의 형식. AI가 고르는 도구를 새로 만들면 여기에 더한다.
TOOL_PARAMS: dict[str, dict[str, JsonValue]] = {
    "product_views": _params(ProductConditions, *_PRODUCT, "entry_path"),
    "product_sales": _params(ProductConditions, *_PRODUCT),
    "stock": _params(ProductConditions, *_PRODUCT, "size_code"),
    "price_changes": _params(ProductConditions, *_PRODUCT),
    "other_promotions": _params(ProductConditions, *_PRODUCT),
    "company_documents": _params(DocumentConditions, "search_texts", "include_previous"),
    "past_cases": {"type": "object", "properties": {}, "additionalProperties": False},
}


class WrongFormat(Exception):
    """받을 형식과 다르다. 글은 다시 부를 때 지시문에 붙이므로 AI가 쓴 말을 넣지 않는다."""


def schema_to_send(request: LlmRequest) -> dict[str, JsonValue]:
    """도구가 없으면 받을 형식 그대로다. 있으면 답과 고른 도구 가운데 하나를 쓰게 감싼다."""
    if request.tools is None:
        return request.output_schema
    answer = deepcopy(request.output_schema)
    # "#/$defs/이름"은 맨 위를 가리키므로 안으로 옮기면 찾지 못한다.
    defs = answer.pop("$defs", None)
    choices: list[JsonValue] = [_one_key("answer", answer)]
    choices += [_one_key("tool_call", _tool_schema(name)) for name in request.tools]
    schema: dict[str, JsonValue] = {"anyOf": choices}
    if defs is not None:
        schema["$defs"] = defs
    return schema


def _one_key(name: str, schema: JsonValue) -> JsonValue:
    return {
        "type": "object",
        "properties": {name: schema},
        "required": [name],
        "additionalProperties": False,
    }


def _tool_schema(name: str) -> JsonValue:
    if name not in TOOL_PARAMS:
        raise ValueError(f"{name}의 조건이 TOOL_PARAMS에 없다")
    return {
        "type": "object",
        "properties": {
            "name": {"type": "string", "enum": [name]},
            "params": TOOL_PARAMS[name],
            "reason": {"type": "string", "minLength": 1},
        },
        "required": ["name", "params", "reason"],
        "additionalProperties": False,
    }


def read_answer(
    text: str, schema: dict[str, JsonValue], has_tools: bool
) -> tuple[dict[str, JsonValue] | None, ToolCall | None]:
    """형식에 맞으면 (답, 고른 도구)를 준다. 둘 가운데 하나는 None이다."""
    try:
        value = json.loads(text, parse_constant=_refuse, parse_float=_finite)
    except json.JSONDecodeError as error:
        raise WrongFormat(f"JSON이 아니다: {error}") from None
    except ValueError:
        raise WrongFormat("쓸 수 없는 숫자가 있다") from None
    if not isinstance(value, dict):
        raise WrongFormat("맨 바깥이 객체가 아니다")
    check(value, _chosen(value, schema) if has_tools else schema)
    if not has_tools:
        return value, None
    if "tool_call" in value:
        return None, ToolCall.model_validate(value["tool_call"])
    if not isinstance(value["answer"], dict):
        raise WrongFormat("answer가 객체가 아니다")
    return value["answer"], None


def _chosen(value: dict[str, Any], schema: dict[str, Any]) -> dict[str, JsonValue]:
    """AI가 고른 갈래의 형식. anyOf 전체와 견주면 어디가 틀렸는지 알려 줄 수 없다."""
    names: list[str] = []
    for choice in schema["anyOf"]:
        part = choice["properties"]
        if "answer" in part:
            if value.keys() == {"answer"}:
                return choice | {"$defs": schema.get("$defs", {})}
            continue
        (name,) = part["tool_call"]["properties"]["name"]["enum"]
        names.append(name)
        call = value.get("tool_call")
        if value.keys() == {"tool_call"} and isinstance(call, dict) and call.get("name") == name:
            return choice
    raise WrongFormat(
        "맨 바깥에는 answer와 tool_call 가운데 하나만 쓴다. "
        f"tool_call의 name은 {', '.join(names)} 가운데 하나다"
    )


def check(value: Any, schema: dict[str, JsonValue]) -> None:
    errors = sorted(Draft202012Validator(schema).iter_errors(value), key=lambda e: e.json_path)
    if errors:
        known = _property_names(schema)
        raise WrongFormat("\n".join(_explain(each, known) for each in errors[:5]))


def _property_names(schema: Any) -> set[str]:
    """형식에 적힌 칸의 이름."""
    if isinstance(schema, list):
        return {name for each in schema for name in _property_names(each)}
    if not isinstance(schema, dict):
        return set()
    own = schema.get("properties")
    names = set(own) if isinstance(own, dict) else set[str]()
    return names | {name for each in schema.values() for name in _property_names(each)}


def _explain(error: ValidationError, known: set[str]) -> str:
    """틀린 곳과 지킬 규칙. error.message에는 AI가 쓴 값이 들어 있어 쓰지 않는다."""
    rule: Any = error.validator_value
    if error.validator == "additionalProperties" and isinstance(error.schema, dict):
        rule = {"쓸 수 있는 칸": list(error.schema.get("properties", {}))}
    # 이름을 마음대로 짓는 칸이면 경로에도 AI가 쓴 말이 들어 있다.
    parts = [
        f"[{part}]" if isinstance(part, int) else f".{part}" if part in known else ".<이름>"
        for part in error.absolute_path
    ]
    return f"${''.join(parts)}: {error.validator} {json.dumps(rule, ensure_ascii=False)[:500]}"


def _refuse(_: str) -> None:
    raise ValueError


def _finite(number: str) -> float:
    """1e999는 inf가 되어 계약에도 DB에도 넣을 수 없다."""
    if not math.isfinite(value := float(number)):
        raise ValueError
    return value
