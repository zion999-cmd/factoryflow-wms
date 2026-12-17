import { expect, it } from 'vitest';
import { planMessage } from './replenishmentFacts';

it('只展示服务端确认的补货数量和来源，不把不可用来源显示为可下达', () => {
  const plan = { suggested_qty: '3.2500', source_code: 'B1', reasons: ['no_free_source_stock'] };
  expect(planMessage({ ...plan, reasons: [] }, 'kg')).toBe('建议从 B1 补入 3.2500 kg');
  expect(planMessage({ ...plan, suggested_qty: '0' }, 'kg')).toContain('来源没有可用于补货');
});
