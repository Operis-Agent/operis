"""두 그룹의 1인당 값 차이와 95% 신뢰구간. 식은 docs/data-dashboard/metrics.md 3절."""

from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from math import erfc, sqrt
from typing import Literal

Z_95 = 1.95996

Verdict = Literal["decreased", "increased", "no_clear_diff"]


@dataclass(frozen=True)
class GroupSums:
    """한 그룹의 합계. 사지 않은 고객도 0으로 세고, 제곱은 고객마다 먼저 더한 뒤 한다."""

    n: int  # 고객 수
    s1: int | Decimal  # 고객별 값의 합
    s2: int | Decimal  # 고객별 값을 제곱한 것의 합


@dataclass(frozen=True)
class Comparison:
    """A−B. 구간을 계산할 수 없으면 ci_low, ci_high, p_value, verdict가 모두 None이다."""

    a_value: float
    b_value: float
    diff: float
    ci_low: float | None = None
    ci_high: float | None = None
    p_value: float | None = None

    @property
    def verdict(self) -> Verdict | None:
        if self.ci_low is None or self.ci_high is None:
            return None
        if self.ci_low > 0:
            return "increased"
        return "decreased" if self.ci_high < 0 else "no_clear_diff"


def compare(a: GroupSums, b: GroupSums) -> Comparison | None:
    """A와 B를 비교한다. 한 그룹이라도 고객이 없으면 평균을 낼 수 없어 None이다."""
    if a.n == 0 or b.n == 0:
        return None

    # 제곱의 합은 수백조라 float로 빼면 끝자리가 틀어진다. 분수로 계산하고 끝에서만 바꾼다.
    a_mean, b_mean = Fraction(a.s1) / a.n, Fraction(b.s1) / b.n
    a_value, b_value, diff = float(a_mean), float(b_mean), float(a_mean - b_mean)
    if a.n == 1 or b.n == 1:
        return Comparison(a_value, b_value, diff)

    squared_error = _variance(a, a_mean) / a.n + _variance(b, b_mean) / b.n
    if squared_error == 0:
        return Comparison(a_value, b_value, diff)

    error = sqrt(squared_error)
    p_value = erfc(abs(diff) / error / sqrt(2))
    return Comparison(a_value, b_value, diff, diff - Z_95 * error, diff + Z_95 * error, p_value)


def _variance(group: GroupSums, mean: Fraction) -> Fraction:
    return (Fraction(group.s2) - group.n * mean**2) / (group.n - 1)
