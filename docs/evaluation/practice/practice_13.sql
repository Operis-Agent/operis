-- P-연습-13: 비교 니트 PRD-00056의 할인 전 가격이 1.27부터 10% 오른다. A그룹이 덜 보고 덜 산 것은 그 전부터다
-- 시연 DB의 사본에서만 돌린다: createdb -T posong_demo_offset practice_13
do $$ begin if current_database() not like 'practice%' then raise exception '사본이 아닙니다: %', current_database(); end if; end $$;
set timezone = 'Asia/Seoul';
begin;
-- 이미 결제된 금액은 바꾸지 않는다
update catalog.sku_prices pr set valid_to = '2027-01-27' from catalog.skus s join catalog.products p using (product_id)
where s.sku_id = pr.sku_id and product_code = 'PRD-00056' and valid_to is null;
insert into catalog.sku_prices (sku_id, valid_from, valid_to, unit_price)
select sku_id, '2027-01-27', null, round(unit_price * 1.1, -2)
from catalog.sku_prices join catalog.skus using (sku_id) join catalog.products using (product_id)
where product_code = 'PRD-00056' and valid_to = '2027-01-27';
commit;
