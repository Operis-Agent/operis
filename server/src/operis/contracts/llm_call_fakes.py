"""계약 2의 가짜 결과. 1.27 결과를 조사하며 볼 자료를 고르게 한 호출이다. 토큰과 시간은 [예시]다."""

from operis.contracts.llm_call import LlmRequest, LlmResponse, ToolCall

REQUEST_CHOOSE_SOURCE = LlmRequest(
    task="investigation",
    prompt_name="investigation.plan",
    prompt_version="v3",
    context=[],
    output_schema={"type": "object"},
    tools=["product_views", "stock"],
    run_id=12,
    step="choose_source",
)

RESPONSE_TOOL_CALL = LlmResponse(
    status="ok",
    answer=None,
    tool_call=ToolCall(
        name="product_views",
        params={
            "product_group": "non_promo",
            "period_from": "2027-01-21",
            "period_to": "2027-01-27",
            "entry_path": "home_banner",
        },
        reason="볼 기회가 A에서만 줄었는지 가른다.",
    ),
    tokens_in=1800,
    tokens_out=90,
    latency_ms=2100,
    model="gemini-3.6-flash",
    prompt_version="v3",
)

RESPONSE_ANSWER = LlmResponse(
    status="ok",
    answer={"answer_text": "비교 니트를 볼 기회가 줄어든 것이 영향을 줬을 수 있습니다."},
    tool_call=None,
    tokens_in=2400,
    tokens_out=120,
    latency_ms=2600,
    model="gemini-3.6-flash",
    prompt_version="v3",
)

# 다시 불러도 답하지 않았다. 토큰은 알 수 없다.
RESPONSE_UNAVAILABLE = LlmResponse(
    status="unavailable",
    answer=None,
    tool_call=None,
    tokens_in=None,
    tokens_out=None,
    latency_ms=4000,
    model="gemini-3.6-flash",
    prompt_version="v3",
)
