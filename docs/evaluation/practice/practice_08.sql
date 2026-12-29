-- P-연습-08: A그룹의 행동 기록만 1.23과 1.24의 18시부터 24시까지 빠진다
-- 시연 DB의 사본에서만 돌린다: createdb -T posong_demo_growth practice_08 뒤 psql -v ON_ERROR_STOP=1 -d practice_08 -f practice_08.sql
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
delete from experiment.customer_events e using experiment.assignments a where a.customer_id = e.customer_id and arm_code = 'A' and occurred_at >= '2027-01-23 18:00' and occurred_at < '2027-01-24 00:00';
update experiment.collection_day_coverage set status = 'partial', gap_from = '2027-01-23 18:00', gap_to = '2027-01-24 00:00', note = '이 구간의 행동 기록이 들어오지 않음' where coverage_date = '2027-01-23' and stream = 'event' and arm_code = 'A';
delete from experiment.customer_events e using experiment.assignments a where a.customer_id = e.customer_id and arm_code = 'A' and occurred_at >= '2027-01-24 18:00' and occurred_at < '2027-01-25 00:00';
update experiment.collection_day_coverage set status = 'partial', gap_from = '2027-01-24 18:00', gap_to = '2027-01-25 00:00', note = '이 구간의 행동 기록이 들어오지 않음' where coverage_date = '2027-01-24' and stream = 'event' and arm_code = 'A';
alter table experiment.customer_events enable trigger customer_events_append_only;
commit;
