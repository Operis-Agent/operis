-- P-연습-12: 비교 니트의 홈 배너 조회가 1.24~1.26 사흘만 A그룹에서 줄고, 그 앞과 뒤는 원래대로다. 결제는 바꾸지 않는다
-- 시연 DB의 사본에서만 돌린다: createdb -T posong_demo_growth practice_12
do $$ begin if current_database() not like 'practice%' then raise exception '사본이 아닙니다: %', current_database(); end if; end $$;
set timezone = 'Asia/Seoul';
begin;
alter table experiment.customer_events disable trigger customer_events_append_only;
-- 사지 않은 고객의 조회만 지운다
with src as (
  select event_id, row_number() over (partition by product_id order by md5(event_key)) r, count(*) over (partition by product_id) c
  from experiment.customer_events ev join experiment.assignments a using (customer_id) join experiment.experiment_products x using (product_id)
  where event_type = 'product_view' and entry_path = 'home_banner' and arm_code = 'A' and role = 'comparison' and occurred_at >= assigned_at and occurred_at >= '2027-01-24' and occurred_at < '2027-01-27'
    and not exists (select 1 from oms.orders o join oms.order_items using (order_id) join catalog.skus s using (sku_id) where o.customer_id = ev.customer_id and s.product_id = ev.product_id and paid_at >= assigned_at)
)
delete from experiment.customer_events ev using src where ev.event_id = src.event_id and src.r <= round(src.c * 0.9);
alter table experiment.customer_events enable trigger customer_events_append_only;
commit;
