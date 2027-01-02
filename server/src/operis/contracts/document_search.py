"""계약 5. 사내 문서와 과거 사례 한 줄의 values. 칸의 뜻은 docs/chat/document-search.md 5, 6절.

바깥 틀은 계약 1의 ToolResult다. 줄에 넣을 때는 model_dump(mode="json")으로 바꾸고, 읽을 때는
CompanyDocument.model_validate(row.values)로 되돌린다.
"""

from datetime import date
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from operis.contracts.tool_result import Diff, _Contract

Text = Annotated[str, Field(min_length=1)]
SecurityLevel = Literal["일반", "대외비"]
AskerRole = Literal["promo_marketer", "next_promo_owner", "marketing_lead"]
MetricName = Literal["promo", "non_promo", "all"]
ConditionField = Literal["slot_location", "product_category", "discount_rate", "season"]

# 직무마다 볼 수 있는 대외비 자료(docs/common/security.md 1절). 문서 코드의 앞부분으로 적는다.
# 품의서는 MK-, 캠페인 기획서는 CMP-, 과거 프로모션 기록은 REC-로 시작한다.
_MARKETING_TEAM = ("POL-PROMO", "CMP", "MK", "REC")
CONFIDENTIAL_DOCS: dict[AskerRole, tuple[str, ...]] = {
    "promo_marketer": (*_MARKETING_TEAM, "TERMS"),
    "next_promo_owner": (*_MARKETING_TEAM, "TERMS"),
    "marketing_lead": _MARKETING_TEAM,
}


def can_read(asker_role: AskerRole | None, doc_code: str, security_level: str) -> bool:
    """목록에 없는 대외비는 아무도 못 본다. 묻는 사람이 없으면 세 직무가 모두 볼 수 있어야 한다."""
    if security_level == "일반":
        return True
    readable = [CONFIDENTIAL_DOCS[asker_role]] if asker_role else CONFIDENTIAL_DOCS.values()
    return all(any(f"{doc_code}-".startswith(f"{name}-") for name in names) for names in readable)


class CompanyDocument(_Contract):
    """조항 하나. 줄의 row_key는 조항 이름표 `문서 코드/판/조/항`이다."""

    doc_name: Text
    clause: Text
    version: Text
    effective_date: date
    is_current: bool
    security_level: SecurityLevel
    content: Text


class DocumentConditions(_Contract):
    # 잘못 넣은 값도 결과에 그대로 남으므로 찾을 말의 개수(1~3)는 도구가 확인한다.
    search_texts: list[str]
    include_previous: bool
    asker_role: AskerRole | None


class PastMetric(Diff):
    """그때의 고객 1인당 결제액 차이(A−B, 원)와 이번 행사와 견줄 수 있는지."""

    name: MetricName
    comparable: bool
    reason: Text | None

    @model_validator(mode="after")
    def _check_reason(self) -> Self:
        if self.comparable != (self.reason is None):
            raise ValueError("reason은 견줄 수 없을 때만, 그때는 반드시 적는다")
        return self


class SharedCondition(_Contract):
    field: ConditionField
    value: Text


class ChangedCondition(_Contract):
    field: ConditionField
    past: Text
    current: Text


class PastCase(_Contract):
    """과거 기록 하나. 줄의 row_key는 record_code다."""

    record_code: Text
    event_name: Text | None
    period_from: date | None
    period_to: date | None
    decision: Literal["expand", "keep", "hold"]
    decision_reason: Text | None
    metrics: list[PastMetric]
    similarities: list[SharedCondition]
    differences: list[ChangedCondition]
    is_similar: bool
    security_level: SecurityLevel


class PastCaseConditions(_Contract):
    experiment_id: int
