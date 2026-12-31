"""계약 1. 모든 도구가 돌려주는 값. 칸의 뜻은 docs/tools/tools.md 1, 2절."""

from datetime import date, timedelta, timezone
from typing import Annotated, Literal, Self

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    model_validator,
)

KST = timezone(timedelta(hours=9))

KstDatetime = Annotated[AwareDatetime, AfterValidator(lambda at: at.astimezone(KST))]
QueryStatus = Literal["ok", "missing", "permission_denied", "query_failed", "invalid_input"]
RowStatus = Literal["ok", "low_count"]
Verdict = Literal["decreased", "increased", "no_clear_diff"]
ProductGroup = Literal["promo", "comparison", "non_promo"]
EntryPath = Literal["home_banner", "search", "list", "other"]


class _Contract(BaseModel):
    # 받는 쪽이 모르는 칸은 무시한다(docs/업무_연결과_계약.md 5절).
    model_config = ConfigDict(
        frozen=True, validate_by_name=True, serialize_by_alias=True, allow_inf_nan=False
    )


class Diff(_Contract):
    """A−B와 95% 신뢰구간. 구간을 계산할 수 없으면 ci_low와 ci_high가 함께 None이다."""

    value: float
    ci_low: float | None
    ci_high: float | None

    @model_validator(mode="after")
    def _check(self) -> Self:
        if (self.ci_low is None) != (self.ci_high is None):
            raise ValueError("ci_low와 ci_high는 함께 비운다")
        return self


class Gap(_Contract):
    """기록이 빠진 때와 그룹. from은 Python에서 쓸 수 없는 이름이라 from_으로 읽는다."""

    from_: KstDatetime = Field(validation_alias="from", serialization_alias="from")
    to: KstDatetime
    arm: Literal["A", "B", "both"]


class ResultRow(_Contract):
    row_key: str
    status: RowStatus
    values: dict[str, JsonValue] | None
    unit: str | None
    diff: Diff | None
    verdict: Verdict | None

    @model_validator(mode="after")
    def _check(self) -> Self:
        if (self.status == "low_count") != (self.values is None):
            raise ValueError("values는 low_count인 줄에서만 비운다")
        if self.values is None and self.diff is not None:
            raise ValueError("low_count인 줄에는 diff를 주지 않는다")
        has_interval = self.diff is not None and self.diff.ci_low is not None
        if has_interval != (self.verdict is not None):
            raise ValueError("verdict는 신뢰구간이 있을 때만, 있으면 반드시 적는다")
        return self


class ProductConditions(_Contract):
    """상품과 날짜로 좁히는 다섯 도구의 조건. 결과의 conditions에는 쓰지 않은 칸도 남는다."""

    product_group: ProductGroup | None = None
    product_codes: list[str] | None = None
    period_from: date
    period_to: date
    entry_path: EntryPath | None = None
    size_code: str | None = None
    product_count: int | None = None


class ToolResult(_Contract):
    """칸을 빼면 오류다. 값이 없으면 None인지 빈 목록인지 도구가 정해 적는다."""

    query_no: int = Field(ge=1)
    status: QueryStatus
    rows: list[ResultRow]
    product_names: dict[str, str] | None
    shared_by_both: bool | None
    conditions: dict[str, JsonValue]
    as_of: KstDatetime | None
    sources: list[str]
    gaps: list[Gap] | None
    next_action: str | None

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.status != "ok" and self.rows:
            raise ValueError("ok가 아니면 rows를 비운다")
        if self.as_of is None and self.status != "query_failed":
            raise ValueError("as_of는 기준 시각이 없어 조회하지 못했을 때만 비운다")
        if self.status == "missing" and not self.gaps:
            raise ValueError("missing이면 빠진 구간을 적는다")
        if len({row.row_key for row in self.rows}) != len(self.rows):
            raise ValueError("row_key가 겹친다")
        # ok가 아니면 rows가 비어 있으므로 여기서 함께 걸린다.
        needs_guide = not self.rows or any(row.status == "low_count" for row in self.rows)
        if needs_guide and not self.next_action:
            raise ValueError("줄이 없거나 가린 줄이 있으면 next_action을 적는다")
        return self
