"""행사 상품마다 승인한 할인율 칸. docs/infra-api/operis-database.md 3-1절"""

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 승인한 판의 상품은 UPDATE가 막혀 있어, 형식을 바꾸는 명령으로 채운다.
    # 이 명령에는 조회를 바로 쓸 수 없어 판의 할인율을 읽는 임시 함수를 거친다.
    op.execute("""
        create function pg_temp.version_discount(bigint) returns integer language sql stable
        as 'select discount_bps from experiment.experiment_versions where version_id = $1'
    """)
    op.execute("alter table experiment.experiment_products add column discount_bps integer")
    op.execute("""
        alter table experiment.experiment_products
            alter column discount_bps type integer
                using case when role = 'promo' then pg_temp.version_discount(version_id) end
    """)
    # 행사 상품의 할인율을 모르는 채로 두지 않는다. 할인이 없으면 0이다.
    op.execute("""
        alter table experiment.experiment_products
            add constraint experiment_products_discount_bps_check
                check (discount_bps between 0 and 10000),
            add constraint experiment_products_discount_role_check
                check ((role = 'promo') = (discount_bps is not null))
    """)
    op.execute("drop function pg_temp.version_discount(bigint)")
