import {expect, test} from 'vitest';
import {links} from './links';

test('从已核对的嵌套入库、收货和出库结果形成站内链接',()=>{
  const result={orders:{rows:[{order_no:'A/B'}]},receipts:{rows:[{receipt_no:'R 1'}]}};
  expect(links({kind:'tool',key:'CAP-WEB-001',result})).toEqual([
    {label:'单据 A/B',to:'/inbound?search=A%2FB'},{label:'收货 R 1',to:'/inbound?tab=receipts&search=R%201'}]);
  expect(links({kind:'analysis',key:'CAP-WEB-001',result})).toEqual([]);
  expect(links({kind:'tool',key:'CAP-WEB-002',result:{rows:[{order_no:'OUT'}]}})).toEqual([
    {label:'单据 OUT',to:'/outbound?search=OUT'}]);
});

test('不同仓和货主的同名库位分别保留，明细范围优先',()=>{
  const result={rows:[{location_id:7,location_code:'A',warehouse_id:3,owner_id:4},
    {location_id:8,location_code:'A',warehouse_id:5,owner_id:2}]};
  expect(links({kind:'tool',key:'CAP-WEB-003',payload:{warehouse_id:7},result})).toEqual([
    {label:'库存 A',to:'/inventory?location_id=7',warehouseId:3,ownerId:4},
    {label:'库存 A',to:'/inventory?location_id=8',warehouseId:5,ownerId:2}]);
});
