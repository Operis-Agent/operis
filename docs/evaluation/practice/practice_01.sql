-- P-연습-01: 비교 니트 3개를 A그룹이 홈 배너에서 본 조회를 70% 지운다
-- 시연 DB의 사본에서만 돌린다: createdb -T posong_demo_growth practice_01 뒤 psql -v ON_ERROR_STOP=1 -d practice_01 -f practice_01.sql
do $$ begin if current_database() not like 'practice%' then raise exception '사본이 아닙니다: %', current_database(); end if; end $$;
set timezone = 'Asia/Seoul';
begin;
alter table experiment.customer_events disable trigger customer_events_append_only;
with src as (
  select event_id, row_number() over (partition by product_code order by md5(event_key)) r, count(*) over (partition by product_code) c
  from experiment.customer_events ev join experiment.assignments a using (customer_id) join catalog.products p on p.product_id = ev.product_id
  where event_type = 'product_view' and entry_path = 'home_banner' and arm_code = 'A'
    and occurred_at >= assigned_at and occurred_at < '2027-01-26' and product_code in ('PRD-00056', 'PRD-00092', 'PRD-00124')
)
delete from experiment.customer_events ev using src where ev.event_id = src.event_id and src.r <= round(src.c * 0.7);
alter table experiment.customer_events enable trigger customer_events_append_only;
commit;
