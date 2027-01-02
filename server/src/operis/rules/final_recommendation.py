"""행사가 끝난 뒤의 권장. 규칙은 docs/data-dashboard/final-recommendation.md 1절."""

from dataclasses import dataclass
from typing import Literal

from operis.contracts.tool_result import Verdict
from operis.rules.daily_check import ratio_p_value

HoldReason = Literal[
    "allocation_ratio",  # 배정 비율이 어긋남
    "condition_changed",  # 배너, 연결 페이지, 할인율이 바뀜
    "not_enough_customers",  # 고객 수가 모자라거나 필요한 수를 계산하지 못함
    "unclear",  # 전체 상품의 차이가 뚜렷하지 않음
    "below_min_lift",  # 뚜렷하게 늘었지만 최소 증가액보다 크지 않음
]


@dataclass(frozen=True)
class EndRule:
    """승인할 때 정한 기준. experiment_versions의 칸에서 읽는다."""

    allocation_a_bps: int
    ratio_p_threshold: float
    required_n_per_group: int | None  # 계산하지 못했으면 None
    min_lift_amount: int


@dataclass(frozen=True)
class EndFacts:
    """종료일까지 쌓인 값. 차이는 A−B이고, 계산할 수 없으면 None이다."""

    n_a: int
    n_b: int
    condition_changed: bool  # 품절 상품을 내린 것과 가격 오류를 바로잡은 것은 아니다
    total_diff: float | None
    total_verdict: Verdict | None


@dataclass(frozen=True)
class Recommendation:
    """choice는 record_drafts의 ai_recommendation에 저장한다."""

    choice: Literal["expand", "keep", "hold"]
    hold_reasons: tuple[HoldReason, ...] = ()  # 설계의 순서대로. hold가 아니면 비어 있다


def recommend(facts: EndFacts, rule: EndRule) -> Recommendation:
    """빠진 날을 채우거나 '복구할 수 없음'을 확인한 뒤에 부른다."""
    reasons: list[HoldReason] = []
    ratio_p = ratio_p_value(facts.n_a, facts.n_b, rule.allocation_a_bps)
    if ratio_p < rule.ratio_p_threshold:
        reasons.append("allocation_ratio")
    if facts.condition_changed:
        reasons.append("condition_changed")
    required = rule.required_n_per_group
    if required is None or min(facts.n_a, facts.n_b) < required:
        reasons.append("not_enough_customers")
    if reasons:
        return Recommendation("hold", tuple(reasons))

    if facts.total_verdict == "decreased":
        return Recommendation("keep")
    if facts.total_verdict != "increased" or facts.total_diff is None:
        return Recommendation("hold", ("unclear",))
    if facts.total_diff > rule.min_lift_amount:
        return Recommendation("expand")
    return Recommendation("hold", ("below_min_lift",))
