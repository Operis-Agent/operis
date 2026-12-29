-- P-연습-09: 비행사 니트가 줄어 자기잠식으로 판단했던 과거 기록을 더한다. 이번 행사의 데이터는 바꾸지 않는다
-- 시연 DB의 사본에서만 돌린다: createdb -T posong_demo_growth practice_09 뒤 psql -v ON_ERROR_STOP=1 -d practice_09 -f practice_09.sql
do $$ begin if current_database() not like 'practice%' then raise exception '사본이 아닙니다: %', current_database(); end if; end $$;
set timezone = 'Asia/Seoul';
begin;
-- 지어낸 과거 행사다[예시]. 이 문제에서만 쓴다
insert into experiment.promotion_records (record_code, is_demo, event_name, period_start, period_end, slot_location, product_group, discount_bps, past_decision, past_decision_reason, summary, metrics, as_of_at, refund_note, status, confirmed_by, confirmed_at, created_at, security_level)
select 'REC-2026-09-KNIT', true, '2026 가을 니트 기획전', '2026-09-10', '2026-09-23', '홈 첫 배너', '니트', 1500, 'keep',
  '행사 초반부터 비행사 니트의 홈 배너 조회와 결제액이 함께 줄었고, 전체 결제액은 늘지 않았다.',
  '홈 첫 배너를 니트 기획전으로 바꾼 14일. 행사 니트는 늘었지만 비행사 니트가 줄어 기존안을 유지했다.',
  '{"unit": "고객 1인당 결제액(원)", "promo": {"a": 5400, "b": 3500, "ci": [1200, 2600], "diff": 1900}, "total": {"a": 18300, "b": 18500, "ci": [-1700, 1300], "diff": -200}, "period": {"to": "2026-09-23", "from": "2026-09-10"}, "nonpromo": {"a": 12900, "b": 15000, "ci": [-3300, -900], "diff": -2100}, "customers": {"a": 18020, "b": 17980}}'::jsonb,
  '2026-09-24 06:00', refund_note, 'confirmed', confirmed_by, '2026-09-24 14:00', '2026-09-24 14:00', security_level
from experiment.promotion_records where record_code = 'REC-2026-01-KNIT';
commit;
