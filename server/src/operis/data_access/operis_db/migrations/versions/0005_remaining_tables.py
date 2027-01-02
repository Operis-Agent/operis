"""설정안, 기록 초안, 문서, 계정의 테이블과 승인 기준 칸. docs/infra-api/operis-database.md 3절"""

from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        create table experiment.experiment_version_promotions (
            version_id bigint not null references experiment.experiment_versions,
            promotion_id bigint not null references marketing.promotions,
            primary key (version_id, promotion_id)
        )
    """)
    op.execute("""
        create trigger version_promotions_freeze
            before insert or delete or update on experiment.experiment_version_promotions
            for each row execute function experiment.children_freeze()
    """)

    op.execute("""
        create table experiment.experiment_plan_drafts (
            experiment_id bigint not null references experiment.experiments,
            draft_no integer not null check (draft_no >= 1),
            request_text text,
            hypothesis text,
            min_lift_amount bigint check (min_lift_amount > 0),
            min_lift_reason text,
            comparison_products jsonb not null
                check (jsonb_typeof(comparison_products) = 'array'),
            explanation text,
            changes jsonb check (jsonb_typeof(changes) = 'array'),
            created_at timestamptz not null default experiment.clock(),
            primary key (experiment_id, draft_no),
            constraint experiment_plan_drafts_min_lift_check
                check ((min_lift_amount is null) = (min_lift_reason is null))
        )
    """)
    op.execute("""
        create table experiment.record_drafts (
            experiment_id bigint primary key references experiment.experiments,
            metrics jsonb not null check (jsonb_typeof(metrics) = 'object'),
            funnel jsonb check (jsonb_typeof(funnel) = 'object'),
            summary text,
            ai_recommendation text not null
                check (ai_recommendation in ('expand', 'keep', 'hold')),
            ai_reason text,
            followup_checks text,
            empty_reasons jsonb not null check (jsonb_typeof(empty_reasons) = 'object'),
            as_of_at timestamptz not null,
            created_at timestamptz not null default experiment.clock()
        )
    """)
    op.execute("""
        create table experiment.removed_products (
            experiment_id bigint not null references experiment.experiments,
            product_id bigint not null references catalog.products,
            removed_at timestamptz not null,
            created_by text not null,
            created_at timestamptz not null default experiment.clock(),
            primary key (experiment_id, product_id)
        )
    """)
    for table in ("experiment_plan_drafts", "record_drafts", "removed_products"):
        op.execute(f"""
            create trigger {table}_append_only
                before delete or update on experiment.{table}
                for each row execute function experiment.forbid_change()
        """)

    op.execute("""
        create table experiment.substitute_confirmations (
            doc_as_of date not null,
            confirmation_code text not null,
            base_product_id bigint not null references catalog.products,
            target_product_id bigint not null references catalog.products,
            direction text check (direction in ('both', 'one_way')),
            status text not null check (status in ('confirmed', 'not_substitute')),
            valid_from date,
            valid_to date,
            confirmed_on date not null,
            primary key (doc_as_of, confirmation_code),
            constraint substitute_confirmations_products_check
                check (base_product_id <> target_product_id),
            constraint substitute_confirmations_direction_status_check
                check ((status = 'confirmed') = (direction is not null)),
            constraint substitute_confirmations_period_check check (valid_from <= valid_to)
        )
    """)

    op.execute("create extension if not exists vector with schema public")
    op.execute("""
        create table experiment.document_chunks (
            row_key text not null,
            chunk_no integer not null,
            doc_code text not null,
            doc_name text not null,
            clause text not null,
            version text not null,
            effective_date date not null,
            security_level text not null check (security_level in ('일반', '대외비')),
            search_text text not null,
            content text not null,
            embedding public.vector(1024) not null,
            primary key (row_key, chunk_no)
        )
    """)

    op.execute("""
        create table experiment.users (
            user_id text primary key,
            email text not null unique check (email = lower(email)),
            name text not null,
            role text not null
                check (role in ('promo_marketer', 'next_promo_owner', 'marketing_lead')),
            password_hash text not null
        )
    """)

    # 승인한 판은 UPDATE가 막혀 있어 기본값으로 채운다.
    # 순서는 docs/data-dashboard/final-recommendation.md 1절
    op.execute("""
        alter table experiment.experiment_versions
            add column decision_criteria jsonb default '{
                "metrics": ["promo", "total", "nonpromo"],
                "rules": [
                    "배정 비율 문제가 종료 때까지 풀리지 않으면 판단 보류",
                    "실험 중에 배너, 연결 페이지, 할인율이 바뀌면 판단 보류",
                    "필요한 고객 수를 한 그룹이라도 못 채웠거나 계산하지 못하면 판단 보류",
                    "전체 상품이 뚜렷하게 늘고 차이가 최소 증가액보다 크면 확대",
                    "전체 상품이 뚜렷하게 줄어들면 기존안 유지",
                    "그 밖의 경우 판단 보류"
                ]
            }',
            add column applied_draft_no integer,
            add constraint experiment_versions_applied_draft_fkey
                foreign key (experiment_id, applied_draft_no)
                references experiment.experiment_plan_drafts
    """)
    op.execute("""
        alter table experiment.experiment_versions
            alter column decision_criteria drop default,
            add constraint experiment_versions_decision_criteria_check
                check (jsonb_typeof(decision_criteria) = 'object'),
            add constraint experiment_versions_approved_criteria_check
                check (approved_at is null or decision_criteria is not null)
    """)
    # 승인하지 않은 판의 기준은 승인할 때 넣는다.
    op.execute("""
        update experiment.experiment_versions set decision_criteria = null
        where approved_at is null
    """)

    # AI의 도구가 읽는 새 테이블. 덤프를 넣을 때 실행하는 reader_role.sql은
    # 이 테이블이 생기기 전에 돌아 여기서 권한을 준다.
    op.execute("""
        grant select on
            experiment.experiment_version_promotions,
            experiment.experiment_plan_drafts,
            experiment.substitute_confirmations,
            experiment.document_chunks
        to operis_reader
    """)
