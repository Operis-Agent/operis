"""기록 초안을 저장하고, 초안을 만들 때 볼 기록을 읽는다. 설계는 docs/evaluation/record-draft.md."""

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Literal

from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Mapped, Session, mapped_column

from operis.data_access.operis_db.orm import Base

_CONFIRMED_DAYS = text("""
select excluded_date, stream
from experiment.excluded_days
where experiment_id = :experiment_id and confirmed_at <= experiment.clock()
""")

# A/B 배너 이미지는 지금 승인된 설정안의 것만 본다. 승인을 취소하고 바꿔도 앞의 줄은 남는다.
_SAVED_ITEMS = text("""
with timeline as (
    select t.*
    from experiment.decision_timeline t
    join experiment.experiments e using (experiment_code)
    where e.experiment_id = :experiment_id
), assets as (
    select asset_type
    from experiment.record_assets
    where experiment_id = :experiment_id
      and saved_at <= experiment.clock()
      and (asset_type <> 'ab_banner' or banner_id in (
          select a.banner_id
          from experiment.experiment_arms a
          join experiment.approved_versions v using (version_id)
          where v.experiment_id = :experiment_id
      ))
)
select (select min((changed_at at time zone 'Asia/Seoul')::date)
        from timeline where stops_monitoring) as condition_changed_on,
       exists (select from assets where asset_type = 'detail_page') as detail_pages,
       exists (select from assets where asset_type <> 'detail_page') as other_assets,
       exists (select from experiment.assignment_errors
               where experiment_id = :experiment_id
                 and occurred_at <= experiment.clock()) as assignment_errors,
       exists (select from timeline where error_product_code is not null) as price_errors,
       exists (select from experiment.removed_products
               where experiment_id = :experiment_id
                 and created_at <= experiment.clock()) as removed_products,
       exists (select from experiment.daily_checks
               where experiment_id = :experiment_id and alert_sent
                 and as_of_at <= experiment.clock()) as alerts,
       exists (select from timeline where kind = 'running_judgment') as running_judgments
""")


class RecordDraft(Base):
    """한 번 저장하면 고치거나 지울 수 없다."""

    __tablename__ = "record_drafts"

    experiment_id: Mapped[int] = mapped_column(primary_key=True)
    metrics: Mapped[dict[str, Any]]
    funnel: Mapped[dict[str, Any] | None]
    summary: Mapped[str | None]
    ai_recommendation: Mapped[str]
    ai_reason: Mapped[str | None]
    followup_checks: Mapped[str | None]
    empty_reasons: Mapped[dict[str, Any]]
    as_of_at: Mapped[datetime]


@dataclass(frozen=True)
class SavedItems:
    """행사 중에 남은 기록이 있는지. condition_changed_on은 배너 등이 처음 바뀐 날이다."""

    condition_changed_on: date | None
    detail_pages: bool
    other_assets: bool
    assignment_errors: bool
    price_errors: bool
    removed_products: bool
    alerts: bool
    running_judgments: bool


def saved_items(session: Session, experiment_id: int) -> SavedItems:
    row = session.execute(_SAVED_ITEMS, {"experiment_id": experiment_id}).one()
    return SavedItems(**row._mapping)


def confirmed_days(
    session: Session, experiment_id: int
) -> set[tuple[date, Literal["order", "assignment"]]]:
    """마케터가 '복구할 수 없음'을 확인한 날과 기록의 종류."""
    rows = session.execute(_CONFIRMED_DAYS, {"experiment_id": experiment_id})
    return {(day, stream) for day, stream in rows}


def save_draft(
    session: Session,
    *,
    experiment_id: int,
    metrics: dict[str, Any],
    funnel: dict[str, Any] | None,
    ai_recommendation: Literal["expand", "keep", "hold"],
    summary: str | None,
    ai_reason: str | None,
    followup_checks: str | None,
    empty_reasons: dict[str, str],
    as_of_at: datetime,
) -> bool:
    """초안은 실험마다 한 번만 만든다. 이미 있으면 그대로 두고 False를 준다."""
    statement = (
        insert(RecordDraft)
        .values(
            experiment_id=experiment_id,
            metrics=metrics,
            funnel=funnel,
            summary=summary,
            ai_recommendation=ai_recommendation,
            ai_reason=ai_reason,
            followup_checks=followup_checks,
            empty_reasons=empty_reasons,
            as_of_at=as_of_at,
        )
        .on_conflict_do_nothing()
        .returning(RecordDraft.experiment_id)
    )
    with session.begin():
        return session.scalar(statement) is not None
