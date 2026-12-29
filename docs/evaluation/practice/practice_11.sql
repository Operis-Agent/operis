-- P-연습-11: 조사하는 날(2.1) 6시부터 12시까지 두 그룹의 행동 기록이 빠진다. 팬츠 가격 변경과 코트 행사는 두 그룹이 함께 겪는다
-- 시연 DB의 사본에서만 돌린다: createdb -T posong_demo_offset practice_11 뒤 psql -v ON_ERROR_STOP=1 -d practice_11 -f practice_11.sql
do $$ begin if current_database() not like 'practice%' then raise exception '사본이 아닙니다: %', current_database(); end if; end $$;
set timezone = 'Asia/Seoul';
begin;
alter table experiment.customer_events disable trigger customer_events_append_only;
-- 덤프의 collection_day_coverage에는 그룹 칸이 없다. Operis DB 문서 3절의 변경을 아직 적용하지 않은 사본이면 여기서 arm_code를 더하고 한 줄을 A와 B 두 줄로 나눈다
do $$ declare c text; begin
  if not exists (select 1 from information_schema.columns where table_schema = 'experiment' and table_name = 'collection_day_coverage' and column_name = 'arm_code') then
    alter table experiment.collection_day_coverage add column arm_code text not null default 'A' check (arm_code in ('A', 'B'));
    select conname into c from pg_constraint where conrelid = 'experiment.collection_day_coverage'::regclass and contype = 'p';
    execute 'alter table experiment.collection_day_coverage drop constraint ' || quote_ident(c);
    alter table experiment.collection_day_coverage alter column arm_code drop default, add primary key (experiment_id, coverage_date, stream, arm_code);
    insert into experiment.collection_day_coverage (experiment_id, coverage_date, stream, status, gap_from, gap_to, note, checked_at, arm_code)
    select experiment_id, coverage_date, stream, status, gap_from, gap_to, note, checked_at, 'B' from experiment.collection_day_coverage;
  end if; end $$;
delete from experiment.customer_events e using experiment.assignments a where a.customer_id = e.customer_id and arm_code = 'A' and occurred_at >= '2027-02-01 06:00' and occurred_at < '2027-02-01 12:00';
update experiment.collection_day_coverage set status = 'partial', gap_from = '2027-02-01 06:00', gap_to = '2027-02-01 12:00', note = '이 구간의 행동 기록이 들어오지 않음' where coverage_date = '2027-02-01' and stream = 'event' and arm_code = 'A';
delete from experiment.customer_events e using experiment.assignments a where a.customer_id = e.customer_id and arm_code = 'B' and occurred_at >= '2027-02-01 06:00' and occurred_at < '2027-02-01 12:00';
update experiment.collection_day_coverage set status = 'partial', gap_from = '2027-02-01 06:00', gap_to = '2027-02-01 12:00', note = '이 구간의 행동 기록이 들어오지 않음' where coverage_date = '2027-02-01' and stream = 'event' and arm_code = 'B';
alter table experiment.customer_events enable trigger customer_events_append_only;
-- 팬츠의 할인 전 가격을 1.30부터 10% 올린다. 이미 결제된 금액은 바꾸지 않는다
update catalog.sku_prices pr set valid_to = '2027-01-30' from catalog.skus s join catalog.products p using (product_id)
where s.sku_id = pr.sku_id and product_code = 'PRD-00066' and valid_to is null;
insert into catalog.sku_prices (sku_id, valid_from, valid_to, unit_price)
select sku_id, '2027-01-30', null, round(unit_price * 1.1, -2)
from catalog.sku_prices join catalog.skus using (sku_id) join catalog.products using (product_id)
where product_code = 'PRD-00066' and valid_to = '2027-01-30';
-- 다른 행사 '겨울 코트 모아 보기'. 할인 없이 모아 보여주기만 하는 행사라 결제 금액은 바뀌지 않는다
with c as (insert into marketing.campaigns (campaign_code, name, objective, starts_at, ends_at, status)
  values ('CMP-PRACTICE-11', '겨울 코트 모아 보기', '모아 보기', '2027-01-29', '2027-02-04', 'active') returning campaign_id
), m as (insert into marketing.promotions (promotion_code, campaign_id, name, objective, promotion_type, starts_at, ends_at)
  select 'PRM-PRACTICE-11', campaign_id, '겨울 코트 모아 보기', '모아 보기', 'other', '2027-01-29', '2027-02-04' from c returning promotion_id
), s as (insert into marketing.promotion_status_periods (promotion_id, valid_from, valid_to, status)
  select promotion_id, timestamptz '2027-01-29' - interval '2 days', '2027-01-29'::timestamptz, 'planned' from m union all select promotion_id, '2027-01-29', '2027-02-04', 'active' from m union all select promotion_id, '2027-02-04', null, 'ended' from m
), pp as (insert into marketing.promotion_products (promotion_id, product_id, valid_from, valid_to)
  select promotion_id, product_id, '2027-01-29', '2027-02-04' from m, catalog.products where product_code in ('PRD-00004', 'PRD-00018', 'PRD-00021', 'PRD-00083', 'PRD-00091', 'PRD-00101') returning promotion_product_id, promotion_id)
insert into marketing.promotion_terms (promotion_product_id, promotion_id, valid_from, valid_to, discount_type)
select promotion_product_id, promotion_id, '2027-01-29', '2027-02-04', 'none' from pp;
commit;
