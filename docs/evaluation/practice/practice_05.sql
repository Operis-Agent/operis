-- P-연습-05: 코트 PRD-00004를 A그룹은 홈 배너 대신 검색으로 보게 한다. 결제액은 두 그룹이 비슷하고, L 사이즈는 하루 품절된다
-- 시연 DB의 사본에서만 돌린다: createdb -T posong_demo_offset practice_05 뒤 psql -v ON_ERROR_STOP=1 -d practice_05 -f practice_05.sql
do $$ begin if current_database() not like 'practice%' then raise exception '사본이 아닙니다: %', current_database(); end if; end $$;
set timezone = 'Asia/Seoul';
begin;
alter table experiment.customer_events disable trigger customer_events_append_only;
-- 코트 주문 5건을 B그룹에서 A그룹으로 옮겨 결제액을 비슷하게 만든다
-- 주문의 고객만 바꾸므로 주문 상품, 환불, 할인, 재고 기록은 그대로 이어진다. 산 고객의 조회도 함께 옮긴다
create temp table mv as
with buy as (
  select o.order_id, o.customer_id, p.product_id, o.paid_at,
    coalesce((select min(occurred_at) from experiment.customer_events e where e.customer_id = o.customer_id and e.product_id = p.product_id and event_type = 'product_view' and occurred_at >= assigned_at), o.paid_at) seen
  from oms.orders o join experiment.assignments a using (customer_id) join oms.order_items i using (order_id) join catalog.skus using (sku_id) join catalog.products p using (product_id)
  where arm_code = 'B' and paid_at >= greatest(assigned_at, '2027-01-21') and paid_at < '2027-01-30' and product_code in ('PRD-00004')
    and (select count(*) from oms.order_items z where z.order_id = o.order_id) = 1
    and (select count(*) from oms.orders z where z.customer_id = o.customer_id and z.paid_at >= assigned_at) = 1
), src as (
  select *, row_number() over (order by seen, order_id) r from (select * from buy order by md5(order_id::text) limit 5) z
), dst as (
  select customer_id to_id, assigned_at, row_number() over (order by assigned_at, customer_id) r from experiment.assignments a
  where arm_code = 'A' and not exists (select 1 from oms.orders o where o.customer_id = a.customer_id and o.paid_at >= a.assigned_at)
    and not exists (select 1 from experiment.customer_events e where e.customer_id = a.customer_id and event_type = 'product_view')
)
select src.*, to_id, assigned_at from src join dst using (r);
do $$ begin if (select count(*) from mv) <> 5 or exists (select 1 from mv where assigned_at > seen) then raise exception '옮길 고객을 고르지 못했습니다'; end if; end $$;
update experiment.customer_events e set customer_id = to_id from mv where e.customer_id = mv.customer_id and e.product_id = mv.product_id and event_type = 'product_view' and occurred_at >= seen and occurred_at <= paid_at;
update oms.orders o set customer_id = to_id from mv where o.order_id = mv.order_id;
-- 코트를 본 고객: B그룹은 홈 배너 240명, A그룹은 홈 배너 24명과 검색 216명
-- 같은 경로로 다른 비행사 상품을 본 고객이 1분 뒤에 이 상품도 본 것으로 더한다. 사지는 않는다
with cand as (
  select distinct on (customer_id) to_jsonb(e) j, arm_code, customer_id, e.entry_path path, event_key, e.occurred_at t
  from experiment.customer_events e join experiment.assignments a using (customer_id)
  where event_type = 'product_view' and entry_path in ('home_banner', 'search') and e.occurred_at >= assigned_at and e.occurred_at < timestamptz '2027-01-30' - interval '2 minutes'
    and not exists (select 1 from experiment.experiment_products x where x.product_id = e.product_id and role = 'promo')
    and not exists (select 1 from experiment.customer_events z join catalog.products p using (product_id) where z.customer_id = e.customer_id and product_code = 'PRD-00004')
  order by customer_id, md5(event_key)
), pick as (select *, row_number() over (partition by arm_code, path order by md5(event_key)) k, row_number() over (order by md5(event_key)) r from cand)
insert into experiment.customer_events overriding system value
select (jsonb_populate_record(null::experiment.customer_events, j || jsonb_build_object(
  'event_id', (select max(event_id) from experiment.customer_events) + r, 'event_key', 'practice-' || (j->>'event_id'), 'occurred_at', t + interval '1 minute', 'received_at', t + interval '1 minute',
  'product_id', (select product_id from catalog.products where product_code = 'PRD-00004')))).*
from pick where (arm_code = 'B' and path = 'home_banner' and k <= 240) or (arm_code = 'A' and path = 'home_banner' and k <= 24) or (arm_code = 'A' and path = 'search' and k <= 216);
alter table experiment.customer_events enable trigger customer_events_append_only;
-- 코트 L 사이즈 품절 1.27 09:00 ~ 1.28 15:00. 그 사이에 팔린 기록이 없는 때를 골랐다
create temp table so as select sku_id, movement_no, quantity_after q from wms.inventory_movements join catalog.skus using (sku_id) join catalog.products using (product_id)
where product_code = 'PRD-00004' and size_code = 'L' and occurred_at < '2027-01-27 09:00' order by movement_no desc limit 1;
do $$ begin if exists (select 1 from wms.inventory_movements join so using (sku_id) where occurred_at >= '2027-01-27 09:00' and occurred_at < '2027-01-28 15:00') then raise exception '품절로 둘 때 재고 움직임이 있습니다'; end if; end $$;
-- 마지막 움직임을 가리키는 칸을 잠깐 앞으로 옮겨 두고 번호를 민다
update wms.inventories v set last_movement_no = so.movement_no from so where v.sku_id = so.sku_id;
update wms.inventory_movements m set movement_no = m.movement_no + 1000000 from so where m.sku_id = so.sku_id and m.movement_no > so.movement_no;
update wms.inventory_movements m set movement_no = m.movement_no - 1000000 + 2 from so where m.sku_id = so.sku_id and m.movement_no > 1000000;
insert into wms.inventory_movements (sku_id, movement_no, source_movement_key, movement_type, quantity_delta, quantity_after, occurred_at)
select sku_id, movement_no + 1, 'practice-05-out', 'adjustment', -q, 0, '2027-01-27 09:00'::timestamptz from so
union all select sku_id, movement_no + 2, 'practice-05-in', 'adjustment', q, q, '2027-01-28 15:00' from so;
update wms.inventories v set last_movement_no = (select max(movement_no) from wms.inventory_movements m where m.sku_id = so.sku_id) from so where v.sku_id = so.sku_id;
update wms.inventory_daily_snapshots n set closing_quantity = 0 from so where n.sku_id = so.sku_id and inventory_date = '2027-01-27';
update wms.inventory_daily_snapshots n set opening_quantity = 0 from so where n.sku_id = so.sku_id and inventory_date = '2027-01-28';
insert into wms.stockout_periods (sku_id, started_at, ended_at) select sku_id, '2027-01-27 09:00', '2027-01-28 15:00' from so;
commit;
