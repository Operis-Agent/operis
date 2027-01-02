-- 회사 DB를 읽기만 하는 계정. 상황별 DB마다 한 번씩, DB를 만든 계정으로 실행한다.
--   psql -d posong_demo_offset -v password=비밀번호 -f reader_role.sql
-- 읽는 곳이 늘면 아래 목록에 더한다. 고객 정보와 비밀번호가 든 테이블은 넣지 않는다.
-- Alembic으로 더한 테이블은 이 파일보다 나중에 생기므로 그 변경 파일에서 권한을 준다.

select format('create role operis_reader login password %L', :'password')
where not exists (select from pg_roles where rolname = 'operis_reader') \gexec

grant usage on schema catalog, experiment, marketing to operis_reader;
grant select on
    catalog.categories,
    catalog.products,
    catalog.sku_prices,
    catalog.skus,
    experiment.approved_versions,
    experiment.asof_inventories,
    experiment.asof_sales_day_coverage,
    experiment.asof_stockout_periods,
    experiment.assigned_order_items,
    experiment.assignments,
    experiment.collection_day_coverage,
    experiment.customer_events,
    experiment.demo_clock,
    experiment.experiment_products,
    experiment.experiment_versions,
    experiment.experiments,
    experiment.home_slots,
    experiment.promotion_records,
    marketing.promotion_products,
    marketing.promotion_status_periods,
    marketing.promotions
to operis_reader;

-- 할인 표에는 브랜드 분담률이 함께 있어 도구가 읽는 칸만 연다.
grant select (promotion_product_id, valid_from, valid_to, discount_type, discount_value)
on marketing.promotion_terms to operis_reader;
