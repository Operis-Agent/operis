-- P-연습-07: 비교 니트의 홈 배너 조회와 결제가 처음 5일만 A그룹에서 줄고, 1.26부터는 원래대로다
-- 시연 DB의 사본에서만 돌린다: createdb -T posong_demo_growth practice_07 뒤 psql -v ON_ERROR_STOP=1 -d practice_07 -f practice_07.sql
do $$ begin if current_database() not like 'practice%' then raise exception '사본이 아닙니다: %', current_database(); end if; end $$;
set timezone = 'Asia/Seoul';
begin;
alter table experiment.customer_events disable trigger customer_events_append_only;
-- 1.21~1.25에 A그룹이 산 비교 니트 주문 90건을 B그룹으로 옮긴다
-- 주문의 고객만 바꾸므로 주문 상품, 환불, 할인, 재고 기록은 그대로 이어진다. 산 고객의 조회도 함께 옮긴다
create temp table mv as
with buy as (
  select o.order_id, o.customer_id, p.product_id, o.paid_at,
    coalesce((select min(occurred_at) from experiment.customer_events e where e.customer_id = o.customer_id and e.product_id = p.product_id and event_type = 'product_view' and occurred_at >= assigned_at), o.paid_at) seen
  from oms.orders o join experiment.assignments a using (customer_id) join oms.order_items i using (order_id) join catalog.skus using (sku_id) join catalog.products p using (product_id)
  where arm_code = 'A' and paid_at >= greatest(assigned_at, '2027-01-21') and paid_at < '2027-01-26' and product_code in ('PRD-00036', 'PRD-00048', 'PRD-00056', 'PRD-00092', 'PRD-00097', 'PRD-00119', 'PRD-00124', 'PRD-00163')
    and (select count(*) from oms.order_items z where z.order_id = o.order_id) = 1
    and (select count(*) from oms.orders z where z.customer_id = o.customer_id and z.paid_at >= assigned_at) = 1
), src as (
  select *, row_number() over (order by seen, order_id) r from (select * from buy order by md5(order_id::text) limit 90) z
), dst as (
  select customer_id to_id, assigned_at, row_number() over (order by assigned_at, customer_id) r from experiment.assignments a
  where arm_code = 'B' and not exists (select 1 from oms.orders o where o.customer_id = a.customer_id and o.paid_at >= a.assigned_at)
    and not exists (select 1 from experiment.customer_events e where e.customer_id = a.customer_id and event_type = 'product_view')
)
select src.*, to_id, assigned_at from src join dst using (r);
do $$ begin if (select count(*) from mv) <> 90 or exists (select 1 from mv where assigned_at > seen) then raise exception '옮길 고객을 고르지 못했습니다'; end if; end $$;
update experiment.customer_events e set customer_id = to_id from mv where e.customer_id = mv.customer_id and e.product_id = mv.product_id and event_type = 'product_view' and occurred_at >= seen and occurred_at <= paid_at;
update oms.orders o set customer_id = to_id from mv where o.order_id = mv.order_id;
-- 같은 기간 A그룹의 비교 니트 홈 배너 조회 가운데, 사지 않은 고객의 것을 70% 지운다
with src as (
  select event_id, row_number() over (partition by product_id order by md5(event_key)) r, count(*) over (partition by product_id) c
  from experiment.customer_events ev join experiment.assignments a using (customer_id) join experiment.experiment_products x using (product_id)
  where event_type = 'product_view' and entry_path = 'home_banner' and arm_code = 'A' and role = 'comparison' and occurred_at >= assigned_at and occurred_at < '2027-01-26'
    and not exists (select 1 from oms.orders o join oms.order_items using (order_id) join catalog.skus s using (sku_id) where o.customer_id = ev.customer_id and s.product_id = ev.product_id and paid_at >= assigned_at)
)
delete from experiment.customer_events ev using src where ev.event_id = src.event_id and src.r <= round(src.c * 0.7);
alter table experiment.customer_events enable trigger customer_events_append_only;
commit;
