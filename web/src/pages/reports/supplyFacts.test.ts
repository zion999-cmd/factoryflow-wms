import { expect, it } from 'vitest';
import { demands, readiness } from './supplyFacts';

it('保留零安全线和基本单位，拒绝负值，不提交物料显示文本', () => {
  const row = { product_id: 5, sku: 'ABC', uom: 'kg', qty: ' 3.012 ' };
  expect(demands([{ ...row, safety: '0' }])).toEqual([{ product_id: 5, uom: 'kg', qty: '3.012', safety: '0' }]);
  expect(() => demands([{ ...row, safety: '-1' }])).toThrow();
  expect(() => demands([{ qty: '1' }])).toThrow();
});

it('未展开和真实缺料分别展示', () => {
  expect(demands([])).toEqual([]);
  expect(readiness(null)).toContain('未知');
  expect(readiness(false)).toContain('缺口');
});
