-- P-연습-14: 비교 니트가 아닌 상품 3개를 A그룹이 홈 배너에서 덜 본다. 덜 산 것은 그 가운데 비니 PRD-00104 하나다
-- 시연 DB의 사본에서만 돌린다: createdb -T posong_demo_growth practice_14
do $$ begin if current_database() not like 'practice%' then raise exception '사본이 아닙니다: %', current_database(); end if; end $$;
set timezone = 'Asia/Seoul';
begin;
alter table experiment.customer_events disable trigger customer_events_append_only;
-- 비니 PRD-00104의 주문 5건을 A그룹에서 B그룹으로 옮긴다. 산 고객의 조회도 함께 옮긴다
create temp table mv as
with buy as (
  select o.order_id, o.customer_id, p.product_id, o.paid_at,
    coalesce((select min(occurred_at) from experiment.customer_events e where e.customer_id = o.customer_id and e.product_id = p.product_id and event_type = 'product_view' and occurred_at >= assigned_at), o.paid_at) seen
  from oms.orders o join experiment.assignments a using (customer_id) join oms.order_items i using (order_id) join catalog.skus using (sku_id) join catalog.products p using (product_id)
  where arm_code = 'A' and paid_at >= assigned_at and paid_at < '2027-01-28' and product_code = 'PRD-00104'
    and (select count(*) from oms.order_items z where z.order_id = o.order_id) = 1
), src as (
  select *, row_number() over (order by seen, order_id) r from (select * from buy order by md5(order_id::text) limit 5) z
), dst as (
  select customer_id to_id, assigned_at, row_number() over (order by assigned_at, customer_id) r from experiment.assignments a
  where arm_code = 'B' and not exists (select 1 from oms.orders o where o.customer_id = a.customer_id and o.paid_at >= a.assigned_at)
    and not exists (select 1 from experiment.customer_events e where e.customer_id = a.customer_id and event_type = 'product_view')
)
select src.*, to_id, assigned_at from src join dst using (r);
do $$ begin if (select count(*) from mv) <> 5 or exists (select 1 from mv where assigned_at > seen) then raise exception '옮길 고객을 고르지 못했습니다'; end if; end $$;
update experiment.customer_events e set customer_id = to_id from mv where e.customer_id = mv.customer_id and e.product_id = mv.product_id and event_type = 'product_view' and occurred_at >= seen and occurred_at <= paid_at;
update oms.orders o set customer_id = to_id from mv where o.order_id = mv.order_id;
-- 홈 배너에서 본 고객을 상품마다 B그룹에 많게 더한다. 홈 배너로 다른 비행사 상품을 본 고객이 1분 뒤에 본 것으로 만든다
create temp table goal (product_code text, sec int, b int, a int);
insert into goal values ('PRD-00008', 60, 400, 30), ('PRD-00104', 120, 300, 30), ('PRD-00023', 180, 250, 30);
with cand as (
  select distinct on (g.product_code, customer_id) to_jsonb(e) j, g.*, p.product_id new_id, arm_code, customer_id, event_key, e.occurred_at t
  from goal g join catalog.products p using (product_code) cross join experiment.customer_events e join experiment.assignments s using (customer_id)
  where event_type = 'product_view' and entry_path = 'home_banner' and e.occurred_at >= assigned_at and e.occurred_at < timestamptz '2027-01-28' - interval '5 minutes'
    and not exists (select 1 from experiment.experiment_products x where x.product_id = e.product_id and role = 'promo')
    and not exists (select 1 from experiment.customer_events z where z.customer_id = e.customer_id and z.product_id = p.product_id)
  order by g.product_code, customer_id, md5(event_key)
), pick as (select *, row_number() over (partition by product_code, arm_code order by md5(event_key || product_code)) k, row_number() over (order by product_code, md5(event_key)) r from cand)
insert into experiment.customer_events overriding system value
select (jsonb_populate_record(null::experiment.customer_events, j || jsonb_build_object(
  'event_id', (select max(event_id) from experiment.customer_events) + r, 'event_key', 'practice-' || product_code || '-' || (j->>'event_id'),
  'occurred_at', t + sec * interval '1 second', 'received_at', t + sec * interval '1 second', 'product_id', new_id))).*
from pick where k <= case arm_code when 'B' then b else a end;
-- 원래 데이터에서 우연히 '줄었다'로 나오는 비교 니트 PRD-00163을 맞춘다. B그룹의 홈 배너 조회 가운데 사지 않은 고객의 것 60건을 지운다
delete from experiment.customer_events where event_id in (
  select event_id from experiment.customer_events ev join experiment.assignments a using (customer_id) join catalog.products p using (product_id)
  where event_type = 'product_view' and entry_path = 'home_banner' and arm_code = 'B' and product_code = 'PRD-00163' and occurred_at >= assigned_at and occurred_at < '2027-01-28'
    and not exists (select 1 from oms.orders o join oms.order_items using (order_id) join catalog.skus s using (sku_id) where o.customer_id = ev.customer_id and s.product_id = ev.product_id and paid_at >= assigned_at)
  order by md5(event_key) limit 60);
alter table experiment.customer_events enable trigger customer_events_append_only;
commit;
