import { describe, expect, it } from 'vitest';
import type { DocumentLine } from '../../api/console';
import { executionFacts, pendingLines, qualityName } from './putawayFacts';

describe('上架现场记录', () => {
  it('不重复提交已确认、已过账或已取消的行', () => {
    const lines = ['posted', 'pending', 'confirmed', 'cancelled', 'in_progress']
      .map((state, i) => ({ state, line_no: i + 1, confirmed_qty: '0.0000' } as DocumentLine));
    expect(pendingLines(lines).map(row => row.line_no)).toEqual([2, 5]);
  });
  it('按契约记录实际数量及人工证据，未知状态不能推断可用', () => {
    expect(executionFacts('0.0025', ' 清点 ')).toEqual({ qty: '0.0025', evidence: [{ kind: 'manual', value: '清点' }] });
    expect(executionFacts(2, ' ').evidence).toBeUndefined();
    expect(qualityName('OTHER')).toBe('未知');
  });
});
