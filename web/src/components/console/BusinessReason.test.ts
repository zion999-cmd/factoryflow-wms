import { expect, it } from 'vitest';
import { classification } from './BusinessReason';

const shape = {properties:{business_reason:{
  title:'冻结原因', 'x-action':'freeze', properties:{group:{const:'reason.freeze'}},
}}};

it('限定业务用途，解冻和未取得契约时不沿用冻结选项',()=>{
  const contract={input_schema:shape};
  expect(classification(null,'freeze')).toBeUndefined();
  expect(classification(contract,'release')).toBeUndefined();
  expect(classification(contract,'freeze')).toEqual({group:'reason.freeze',title:'冻结原因'});
});

it('在组合契约中仅选择有分类的动作',()=>{
  const contract={input_schema:{oneOf:[{properties:{}},shape]}};
  expect(classification(contract,'list')).toBeUndefined();
  expect(classification(contract,'freeze')?.group).toBe('reason.freeze');
});
