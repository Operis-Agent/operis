"""기록 초안의 숫자, 권장, 비었을 때의 이유. 설계는 docs/evaluation/record-draft.md 1, 3절."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any, Literal, get_args

import psycopg
from sqlalchemy import func, select

from operis.contracts.tool_result import KST, EntryPath
from operis.data_access.metrics import Comparison
from operis.data_access.operis_db.daily_checks import approved_rules
from operis.data_access.operis_db.orm import operis_session
from operis.data_access.operis_db.record_drafts import SavedItems, confirmed_days, saved_items
from operis.data_access.posong.connection import Scenario, read_posong
from operis.data_access.posong.experiment_days import ExperimentDay
from operis.data_access.posong.price_records import promo_products_without_start_price
from operis.data_access.posong.products import Product, experiment_products
from operis.data_access.posong.sales_metrics import (
    Metric,
    SalesMetrics,
    missing_records,
    sales_days,
    sales_metrics,
)
from operis.data_access.posong.view_metrics import PathsAndProducts, compare_views, view_days
from operis.rules.final_recommendation import EndFacts, EndRule, Recommendation, recommend

# 과거 기록(promotion_records.metrics)과 같은 모양이라야 과거 사례로 다시 찾는다.
_UNIT = "고객 1인당 결제액(원)"
_STREAMS: dict[str, Literal["order", "assignment"]] = {
    "orders": "order",
    "assignments": "assignment",
}


class MissingDaysError(Exception):
    """주문이나 배정 기록이 빠졌고 '복구할 수 없음'을 확인하지 않은 날이 있다."""

    def __init__(self, days: list[date]) -> None:
        super().__init__("기록이 빠진 날을 확인할 때까지 초안을 만들지 않습니다.", days)
        self.days = days


@dataclass(frozen=True)
class DraftNumbers:
    """AI 없이 정해지는 것. 이름이 같은 칸은 record_drafts에 그대로 저장한다."""

    as_of_at: datetime
    facts: EndFacts
    rule: EndRule
    recommendation: Recommendation
    metrics: dict[str, Any]
    funnel: dict[str, Any] | None
    empty_reasons: dict[str, str]


def collect_numbers(
    scenario: Scenario, experiment_id: int, now: datetime | None = None
) -> DraftNumbers:
    """행사가 끝나고 마지막 날까지 마감한 뒤에 부른다. now가 없으면 DB의 시연 시계를 쓴다."""
    with operis_session(scenario, now) as session, session.begin():
        as_of = session.scalar(select(func.experiment.clock()))
        assert as_of is not None
        conn = session.connection().connection.driver_connection
        assert isinstance(conn, psycopg.Connection)
        approved = next(
            (rule for rule in approved_rules(conn) if rule.experiment_id == experiment_id), None
        )
        if approved is None:
            raise ValueError(f"승인된 실험이 아닙니다: {experiment_id}")
        saved = saved_items(session, experiment_id)
        confirmed = confirmed_days(session, experiment_id)

    with read_posong(scenario, as_of) as reader:
        days = [day.day for day in sales_days(reader, experiment_id)]
        first, last = days[0], days[-1]
        at_end = sales_metrics(reader, experiment_id, last)
        unconfirmed = [
            day
            for day in at_end.excluded_dates
            if any(
                (day, _STREAMS[record]) not in confirmed
                for record in missing_records(reader, experiment_id, day)
            )
        ]
        if unconfirmed:
            raise MissingDaysError(unconfirmed)

        # 조건이 바뀌었으면 바뀌기 전날까지의 결과를 참고로 남긴다(기획서 4-5).
        changed_on = saved.condition_changed_on
        if changed_on is not None and changed_on > last:
            changed_on = None
        until = last if changed_on is None else changed_on - timedelta(days=1)
        shown = None
        if until >= first:
            shown = at_end if until == last else sales_metrics(reader, experiment_id, until)

        products = [p for p in experiment_products(reader, experiment_id) if p.role is not None]
        views = [day for day in view_days(reader, experiment_id) if day.day <= until]
        counted = [day.day for day in views if day.counted]
        funnel = None
        if shown is not None and shown.n_a and shown.n_b and counted:
            funnel = _count_viewers(reader, experiment_id, counted, until, products)
        unpriced = promo_products_without_start_price(reader, experiment_id)

    total = at_end.comparisons.get(("total", "cumulative"))
    # 기록에 남기는 고객 수와 권장의 이유가 어긋나지 않게 같은 날까지의 값으로 판단한다.
    judged = shown or at_end
    facts = EndFacts(
        n_a=judged.n_a,
        n_b=judged.n_b,
        condition_changed=changed_on is not None,
        total_diff=total and total.diff,
        total_verdict=total and total.verdict,
    )
    rule = EndRule(
        approved.allocation_a_bps,
        approved.ratio_p_threshold,
        approved.required_n_per_group,
        approved.min_lift_amount,
    )
    reasons = {
        "entry_paths": _no_result_reason(changed_on)
        if changed_on is not None and shown is None
        else _views_reason(views, funnel is None),
        "comparison_products": None
        if any(p.role == "comparison" for p in products)
        else "비교 상품을 고르지 않음",
        "prices": f"행사 상품 {unpriced}개는 행사 시작 때의 가격 기록이 없어 기존 가격을 알 수 없음"
        if unpriced
        else None,
        "excluded_days": None if at_end.excluded_dates else "뺀 날 없음",
        "results": _results_reason(shown, days, changed_on),
        **_saved_reasons(saved),
    }
    return DraftNumbers(
        as_of_at=as_of,
        facts=facts,
        rule=rule,
        recommendation=recommend(facts, rule),
        metrics=_to_metrics(shown, first, until),
        funnel=funnel,
        empty_reasons={item: reason for item, reason in reasons.items() if reason is not None},
    )


def _to_metrics(shown: SalesMetrics | None, first: date, until: date) -> dict[str, Any]:
    """숫자는 반올림하지 않는다. 0에 가까운 구간의 끝이 0이 되면 판정이 바뀐다."""
    if shown is None:
        return {"unit": _UNIT}
    compared = {
        metric: _to_result(comparison)
        for metric in get_args(Metric)
        if (comparison := shown.comparisons.get((metric, "cumulative"))) is not None
    }
    return {
        "unit": _UNIT,
        "period": {"from": first.isoformat(), "to": until.isoformat()},
        "customers": {"a": shown.n_a, "b": shown.n_b},
        **compared,
    }


def _to_result(comparison: Comparison) -> dict[str, Any]:
    ci = None if comparison.ci_low is None else [comparison.ci_low, comparison.ci_high]
    return {"a": comparison.a_value, "b": comparison.b_value, "diff": comparison.diff, "ci": ci}


def _count_viewers(
    conn: psycopg.Connection,
    experiment_id: int,
    dates: list[date],
    until: date,
    products: list[Product],
) -> dict[str, Any]:
    """행사 상품과 비교 상품의 상세 페이지를 본 고객 수. 한 고객이 여러 번 봐도 한 명이다."""
    every: Sequence[EntryPath] = get_args(EntryPath)
    ids = {
        role: [p.id for p in products if p.role == role]
        for role in ("promo", "comparison")
        if any(p.role == role for p in products)
    }
    rows: dict[str, PathsAndProducts] = {p.code: (every, [p.id]) for p in products}
    for role, role_ids in ids.items():
        rows[f"{role}/all"] = (every, role_ids)
        rows |= {f"{role}/{path}": ([path], role_ids) for path in every}
    counts = {
        key: {"a": row.customers["A"], "b": row.customers["B"]}
        for key, row in compare_views(conn, experiment_id, dates, until, rows).items()
    }
    return {
        "entry_paths": {
            role: {path: counts[f"{role}/{path}"] for path in ("all", *every)} for role in ids
        },
        "products": {p.code: counts[p.code] for p in products},
    }


def _views_reason(days: list[ExperimentDay], is_empty: bool) -> str | None:
    gaps = ", ".join(_gap_label(day) for day in days if day.gaps or not day.counted)
    if is_empty:
        return "행동 기록이나 배정된 고객이 없어 유입 수를 셀 수 없음"
    return f"{gaps}의 행동 기록이 빠져 유입 수가 실제보다 적음" if gaps else None


def _gap_label(day: ExperimentDay) -> str:
    """세지 않은 날은 그날을 통째로 뺀 것이라 시간을 적지 않는다."""
    if not day.counted or not day.gaps:
        return _day_label(day.day)
    start, end = day.gaps[0].from_.astimezone(KST), day.gaps[0].to.astimezone(KST)
    last = f"{end:%H:%M}" if end.date() == day.day else "24:00"
    return f"{_day_label(day.day)} {start:%H:%M}~{last}"


def _no_result_reason(changed_on: date) -> str:
    return f"{_day_label(changed_on)}에 조건이 바뀌어 그 전날까지의 결과가 없음"


def _results_reason(
    shown: SalesMetrics | None, days: list[date], changed_on: date | None
) -> str | None:
    if shown is None:
        assert changed_on is not None
        return _no_result_reason(changed_on)
    if not shown.comparisons:
        return "주문이나 배정 기록이 없어 계산할 수 없음"
    notes: list[str] = []
    if changed_on is not None:
        before = _day_label(changed_on - timedelta(days=1))
        notes.append(f"{_day_label(changed_on)}에 조건이 바뀌어 {before}까지의 결과")
    if shown.excluded_dates:
        excluded = ", ".join(map(_day_label, shown.excluded_dates))
        total = sum(changed_on is None or day < changed_on for day in days)
        notes.append(f"{excluded}을 뺀 {total - len(shown.excluded_dates)}일 기준")
    return ". ".join(notes) or None


def _saved_reasons(saved: SavedItems) -> dict[str, str | None]:
    judgment = (
        "알림은 있었지만 남긴 판단이 없음" if saved.alerts else "알림이 없어 남긴 판단이 없음"
    )
    return {
        "detail_pages": None
        if saved.detail_pages
        else "행사 중에 저장한 화면이 없음. 행사가 끝나 당시 화면을 다시 볼 수 없음",
        "assets": None if saved.other_assets else "행사 중에 저장한 자료가 없음",
        "assignment_errors": None if saved.assignment_errors else "0건",
        "price_errors": None if saved.price_errors else "없음",
        "removed_products": None if saved.removed_products else "없음",
        "running_judgment": None if saved.running_judgments else judgment,
    }


def _day_label(day: date) -> str:
    return f"{day.month}월 {day.day}일"
