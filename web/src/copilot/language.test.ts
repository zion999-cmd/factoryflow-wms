import { expect, test } from 'vitest';
import { businessValue } from './language';

test('同一字符串在受控字段与实际业务编码中的显示不同',()=>{
  expect(businessValue('entity','warehouse')).toBe('仓库');
  expect(businessValue('action','create')).toBe('新增');
  for(const key of ['sku','code','lot_code','order_no','assignee','serial','name','note']){
    for(const value of ['warehouse','CAP-MD-012','create','constructor','zone','id'])expect(businessValue(key,value)).toBe(value);
  }
});
