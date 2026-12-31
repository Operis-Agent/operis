-- 결제만 줄어든 경우: A그룹의 홈 배너 조회를 B그룹만큼 채운다. 주문은 건드리지 않는다
-- 시연 DB의 사본에서만 돌린다: createdb -T posong_demo_offset practice_only_sales 뒤 psql -v ON_ERROR_STOP=1 -d practice_only_sales -f only_sales.sql
do $$ begin if current_database() not like 'practice%' then raise exception '사본이 아닙니다: %', current_database(); end if; end $$;
set timezone = 'Asia/Seoul';
begin;
alter table experiment.customer_events disable trigger customer_events_append_only;
with b as (
  select to_jsonb(e) j, e.event_id, e.occurred_at t, row_number() over (partition by a.customer_id order by e.event_id) n, a.customer_id
  from experiment.customer_events e join experiment.assignments a using (customer_id)
  where arm_code = 'B' and event_type = 'product_view' and entry_path = 'home_banner'
), r as (select customer_id, arm_code, assigned_at, row_number() over (partition by arm_code order by assigned_at, customer_id) k from experiment.assignments),
-- 배정된 순서가 같은 A그룹 고객에게 옮긴다. 배정된 시각이 비슷해 배정 전의 조회가 거의 생기지 않는다.
m as (select x.customer_id bid, y.customer_id aid, y.assigned_at from r x join r y using (k) where x.arm_code = 'B' and y.arm_code = 'A' and md5('m' || x.customer_id) < 'e6')
insert into experiment.customer_events overriding system value
select (jsonb_populate_record(null::experiment.customer_events, j || jsonb_build_object(
  'event_id', (select max(event_id) from experiment.customer_events) + row_number() over (order by event_id),
  'event_key', 'practice-' || event_id, 'customer_id', aid))).*
from b join m on m.bid = b.customer_id where t > assigned_at;
alter table experiment.customer_events enable trigger customer_events_append_only;
commit;
