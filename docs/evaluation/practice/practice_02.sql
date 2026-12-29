-- P-연습-02: 롱패딩 PRD-00001을 홈 배너에서 본 고객을 B그룹에만 많게 한다
-- 시연 DB의 사본에서만 돌린다: createdb -T posong_demo_growth practice_02 뒤 psql -v ON_ERROR_STOP=1 -d practice_02 -f practice_02.sql
do $$ begin if current_database() not like 'practice%' then raise exception '사본이 아닙니다: %', current_database(); end if; end $$;
set timezone = 'Asia/Seoul';
begin;
alter table experiment.customer_events disable trigger customer_events_append_only;
with ev as (
  select to_jsonb(e) j, arm_code, customer_id, assigned_at, e.occurred_at, event_type, event_key, product_code
  from experiment.customer_events e join experiment.assignments a using (customer_id) left join catalog.products p on p.product_id = e.product_id
  where e.occurred_at >= assigned_at + interval '2 minutes' and e.occurred_at < '2027-01-25 23:58'
), cand as (
  -- 이 상품을 본 B그룹 고객은 그 1분 전, 나머지는 배너를 누른 1분 뒤에 본 것으로 만든다
  select j, arm_code, customer_id, 0 pri, event_key, occurred_at - interval '1 minute' t from ev where arm_code = 'B' and event_type = 'product_view' and product_code = 'PRD-00001'
  union all
  select j, arm_code, customer_id, 1, event_key, occurred_at + interval '1 minute' from ev where event_type = 'banner_click'
), one as (select distinct on (customer_id) * from cand order by customer_id, pri, md5(event_key)
), pick as (select *, row_number() over (partition by arm_code order by pri, md5(event_key)) k, row_number() over (order by md5(event_key)) r from one)
insert into experiment.customer_events overriding system value
select (jsonb_populate_record(null::experiment.customer_events, j || jsonb_build_object(
  'event_id', (select max(event_id) from experiment.customer_events) + r, 'event_key', 'practice-' || (j->>'event_id'),
  'event_type', 'product_view', 'entry_path', 'home_banner', 'occurred_at', t,
  'product_id', (select product_id from catalog.products where product_code = 'PRD-00001')))).*
from pick where (arm_code = 'B' and k <= 300) or (arm_code = 'A' and k <= 30);
alter table experiment.customer_events enable trigger customer_events_append_only;
commit;
