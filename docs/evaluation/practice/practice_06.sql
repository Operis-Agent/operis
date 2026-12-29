-- P-연습-06: 부츠 PRD-00171을 A그룹이 홈 배너에서 덜 보고 덜 산다. 부츠 행사와 가격 변경은 두 그룹이 함께 겪는다
-- 시연 DB의 사본에서만 돌린다: createdb -T posong_demo_offset practice_06 뒤 psql -v ON_ERROR_STOP=1 -d practice_06 -f practice_06.sql
do $$ begin if current_database() not like 'practice%' then raise exception '사본이 아닙니다: %', current_database(); end if; end $$;
set timezone = 'Asia/Seoul';
begin;
alter table experiment.customer_events disable trigger customer_events_append_only;
-- 부츠 주문 8건을 A그룹에서 B그룹으로 옮긴다
-- 주문의 고객만 바꾸므로 주문 상품, 환불, 할인, 재고 기록은 그대로 이어진다. 산 고객의 조회도 함께 옮긴다
create temp table mv as
with buy as (
  select o.order_id, o.customer_id, p.product_id, o.paid_at,
    coalesce((select min(occurred_at) from experiment.customer_events e where e.customer_id = o.customer_id and e.product_id = p.product_id and event_type = 'product_view' and occurred_at >= assigned_at), o.paid_at) seen
  from oms.orders o join experiment.assignments a using (customer_id) join oms.order_items i using (order_id) join catalog.skus using (sku_id) join catalog.products p using (product_id)
  where arm_code = 'A' and paid_at >= greatest(assigned_at, '2027-01-21') and paid_at < '2027-02-01' and product_code in ('PRD-00171')
    and (select count(*) from oms.order_items z where z.order_id = o.order_id) = 1
    and (select count(*) from oms.orders z where z.customer_id = o.customer_id and z.paid_at >= assigned_at) = 1
), src as (
  select *, row_number() over (order by seen, order_id) r from (select * from buy order by md5(order_id::text) limit 8) z
), dst as (
  select customer_id to_id, assigned_at, row_number() over (order by assigned_at, customer_id) r from experiment.assignments a
  where arm_code = 'B' and not exists (select 1 from oms.orders o where o.customer_id = a.customer_id and o.paid_at >= a.assigned_at)
    and not exists (select 1 from experiment.customer_events e where e.customer_id = a.customer_id and event_type = 'product_view')
)
select src.*, to_id, assigned_at from src join dst using (r);
do $$ begin if (select count(*) from mv) <> 8 or exists (select 1 from mv where assigned_at > seen) then raise exception '옮길 고객을 고르지 못했습니다'; end if; end $$;
update experiment.customer_events e set customer_id = to_id from mv where e.customer_id = mv.customer_id and e.product_id = mv.product_id and event_type = 'product_view' and occurred_at >= seen and occurred_at <= paid_at;
update oms.orders o set customer_id = to_id from mv where o.order_id = mv.order_id;
-- 부츠를 홈 배너에서 본 고객: B그룹 300명, A그룹 30명
-- 같은 경로로 다른 비행사 상품을 본 고객이 1분 뒤에 이 상품도 본 것으로 더한다. 사지는 않는다
with cand as (
  select distinct on (customer_id) to_jsonb(e) j, arm_code, customer_id, e.entry_path path, event_key, e.occurred_at t
  from experiment.customer_events e join experiment.assignments a using (customer_id)
  where event_type = 'product_view' and entry_path in ('home_banner', 'search') and e.occurred_at >= assigned_at and e.occurred_at < timestamptz '2027-02-01' - interval '2 minutes'
    and not exists (select 1 from experiment.experiment_products x where x.product_id = e.product_id and role = 'promo')
    and not exists (select 1 from experiment.customer_events z join catalog.products p using (product_id) where z.customer_id = e.customer_id and product_code = 'PRD-00171')
  order by customer_id, md5(event_key)
), pick as (select *, row_number() over (partition by arm_code, path order by md5(event_key)) k, row_number() over (order by md5(event_key)) r from cand)
insert into experiment.customer_events overriding system value
select (jsonb_populate_record(null::experiment.customer_events, j || jsonb_build_object(
  'event_id', (select max(event_id) from experiment.customer_events) + r, 'event_key', 'practice-' || (j->>'event_id'), 'occurred_at', t + interval '1 minute', 'received_at', t + interval '1 minute',
  'product_id', (select product_id from catalog.products where product_code = 'PRD-00171')))).*
from pick where (arm_code = 'B' and path = 'home_banner' and k <= 300) or (arm_code = 'A' and path = 'home_banner' and k <= 30);
alter table experiment.customer_events enable trigger customer_events_append_only;
-- 부츠의 할인 전 가격을 1.30부터 10% 올린다. 이미 결제된 금액은 바꾸지 않는다
update catalog.sku_prices pr set valid_to = '2027-01-30' from catalog.skus s join catalog.products p using (product_id)
where s.sku_id = pr.sku_id and product_code = 'PRD-00171' and valid_to is null;
insert into catalog.sku_prices (sku_id, valid_from, valid_to, unit_price)
select sku_id, '2027-01-30', null, round(unit_price * 1.1, -2)
from catalog.sku_prices join catalog.skus using (sku_id) join catalog.products using (product_id)
where product_code = 'PRD-00171' and valid_to = '2027-01-30';
-- 다른 행사 '겨울 신발 모아 보기'. 할인 없이 모아 보여주기만 하는 행사라 결제 금액은 바뀌지 않는다
with c as (insert into marketing.campaigns (campaign_code, name, objective, starts_at, ends_at, status)
  values ('CMP-PRACTICE-06', '겨울 신발 모아 보기', '모아 보기', '2027-01-28', '2027-02-04', 'active') returning campaign_id
), m as (insert into marketing.promotions (promotion_code, campaign_id, name, objective, promotion_type, starts_at, ends_at)
  select 'PRM-PRACTICE-06', campaign_id, '겨울 신발 모아 보기', '모아 보기', 'other', '2027-01-28', '2027-02-04' from c returning promotion_id
), s as (insert into marketing.promotion_status_periods (promotion_id, valid_from, valid_to, status)
  select promotion_id, timestamptz '2027-01-28' - interval '2 days', '2027-01-28'::timestamptz, 'planned' from m union all select promotion_id, '2027-01-28', '2027-02-04', 'active' from m union all select promotion_id, '2027-02-04', null, 'ended' from m
), pp as (insert into marketing.promotion_products (promotion_id, product_id, valid_from, valid_to)
  select promotion_id, product_id, '2027-01-28', '2027-02-04' from m, catalog.products where product_code in ('PRD-00031', 'PRD-00070', 'PRD-00135', 'PRD-00145', 'PRD-00171') returning promotion_product_id, promotion_id)
insert into marketing.promotion_terms (promotion_product_id, promotion_id, valid_from, valid_to, discount_type)
select promotion_product_id, promotion_id, '2027-01-28', '2027-02-04', 'none' from pp;
commit;
