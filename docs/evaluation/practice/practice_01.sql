-- P-연습-01: 비교 니트 2개의 홈 배너 조회만 A그룹에서 줄인다
-- 시연 DB의 사본에서만 돌린다: createdb -T posong_demo_growth practice_01 뒤 psql -v ON_ERROR_STOP=1 -d practice_01 -f practice_01.sql
do $$ begin if current_database() not like 'practice%' then raise exception '사본이 아닙니다: %', current_database(); end if; end $$;
set timezone = 'Asia/Seoul';
begin;
alter table experiment.customer_events disable trigger customer_events_append_only;
with src as (
  select event_id, row_number() over (partition by product_code order by md5(event_key)) r, count(*) over (partition by product_code) c
  from experiment.customer_events ev join experiment.assignments a using (customer_id) join catalog.products p on p.product_id = ev.product_id
  where event_type = 'product_view' and entry_path = 'home_banner' and arm_code = 'A'
    and occurred_at >= assigned_at and occurred_at < '2027-01-28' and product_code in ('PRD-00056', 'PRD-00092')
), pick as (select event_id, row_number() over (order by event_id) k from src where r <= round(c * 0.3)
), dst as (
  select product_id, row_number() over (order by product_code) - 1 i from catalog.products
  where product_code in ('PRD-00036', 'PRD-00048', 'PRD-00097', 'PRD-00119', 'PRD-00124', 'PRD-00163')
)
update experiment.customer_events ev set product_id = dst.product_id from pick join dst on dst.i = pick.k % 6 where ev.event_id = pick.event_id;
alter table experiment.customer_events enable trigger customer_events_append_only;
commit;
