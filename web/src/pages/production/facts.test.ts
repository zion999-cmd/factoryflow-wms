import { expect, it } from 'vitest';
import { localTime, quantities } from './facts';

it('物料行只携带稳定物料身份、基本单位与精确数量', () => {
  expect(quantities([{ sku: 'A', product_id: 2, qty: ' 20.0010 ', uom: 'KG' }]))
    .toEqual([{ product_id: 2, qty: '20.0010', uom: 'KG' }]);
  expect(() => quantities([{ qty: '3' }])).toThrow('物料');
});

it('本地表单回显同一工单需求时刻', () => {
  const instant = '2026-12-20T05:30:13.000Z';
  expect(new Date(localTime(instant)).toISOString()).toBe(instant);
});
