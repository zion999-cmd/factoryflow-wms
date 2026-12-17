import { expect, it } from 'vitest';
import { lifeText, allocationReason } from './shelfLife';

it('区分未知、有效、当日截止和已过期', () => {
  expect([null, 7, 0, -1].map(lifeText)).toEqual(['效期未知', '剩余 7 天', '今日到期', '已过期 1 天']);
  expect(allocationReason('lot_blocked')).toBe('批次锁定');
  expect(allocationReason('internal')).not.toContain('internal');
});
