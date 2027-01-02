"""수집 기록을 그룹마다 한 줄로 나누는 칸. docs/infra-api/operis-database.md 3-1절"""

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 있던 줄은 두 그룹의 것이다. 그 줄을 A로 두고 같은 줄을 B로 더한다.
    op.execute("""
        alter table experiment.collection_day_coverage
            add column arm_code text not null default 'A' check (arm_code in ('A', 'B')),
            drop constraint collection_day_coverage_pkey,
            add primary key (experiment_id, coverage_date, stream, arm_code)
    """)
    # 앞으로 넣는 줄은 어느 그룹인지 꼭 적게 한다.
    op.execute("alter table experiment.collection_day_coverage alter column arm_code drop default")
    op.execute("""
        insert into experiment.collection_day_coverage
            (experiment_id, coverage_date, stream, arm_code,
             status, gap_from, gap_to, note, checked_at)
        select experiment_id, coverage_date, stream, 'B',
               status, gap_from, gap_to, note, checked_at
        from experiment.collection_day_coverage
    """)
