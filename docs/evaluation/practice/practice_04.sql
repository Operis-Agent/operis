-- P-연습-04: 롱패딩 PRD-00001의 가격을 1.24부터 10% 올린다. 조회는 바꾸지 않는다
-- 시연 DB의 사본에서만 돌린다: createdb -T posong_demo_growth practice_04 뒤 psql -v ON_ERROR_STOP=1 -d practice_04 -f practice_04.sql
do $$ begin if current_database() not like 'practice%' then raise exception '사본이 아닙니다: %', current_database(); end if; end $$;
set timezone = 'Asia/Seoul';
begin;
with old as (
  select pr.sku_price_id, pr.sku_id, pr.valid_to, pr.unit_price
  from catalog.sku_prices pr join catalog.skus using (sku_id) join catalog.products using (product_id)
  where product_code = 'PRD-00001' and valid_from < '2027-01-24' and coalesce(valid_to, 'infinity') > '2027-01-24'
), closed as (
  update catalog.sku_prices pr set valid_to = '2027-01-24' from old where pr.sku_price_id = old.sku_price_id returning pr.sku_price_id
)
select count(*) as closed_rows from closed;
insert into catalog.sku_prices (sku_id, valid_from, valid_to, unit_price)
select sku_id, '2027-01-24', null, round(unit_price * 1.1, -2)
from catalog.sku_prices join catalog.skus using (sku_id) join catalog.products using (product_id)
where product_code = 'PRD-00001' and valid_to = '2027-01-24';
commit;
