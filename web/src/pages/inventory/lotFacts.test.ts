import { expect, it } from 'vitest';
import { movementName, traceViews } from './lotFacts';

it('按业务权限显示入库和出库范围', () => {
  expect(traceViews(false, false, true).map(v => v.key)).toEqual(['positions', 'production', 'usage', 'movements']);
  expect(traceViews(false, false).map(v => v.key)).toEqual(['positions', 'movements']);
  expect(traceViews(true, false).map(v => v.key)).toEqual(['positions', 'receipts', 'movements']);
  expect(traceViews(false, true).map(v => v.key)).toEqual(['positions', 'reserved', 'shipped', 'movements']);
});

it('不把未知流水解释为收货或发运', () => {
  expect(movementName('shipment')).toBe('发运');
  expect(movementName('other')).toBe('其他库存事务');
});
