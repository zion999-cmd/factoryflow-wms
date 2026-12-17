import { describe, expect, it } from 'vitest';
import { localDateTime, noticePlan, scheduledTime } from './arrivalFacts';

describe('分车到货通知', () => {
  it('按本地时间填写，往返保持时间点，拒绝无效日期', () => {
    const value = '2032-05-22T02:15:00.000Z';
    expect(scheduledTime(localDateTime(value))).toBe(value);
    expect(() => scheduledTime('2032-02-31T08:00')).toThrow();
  });
  it('保留原行号与精度，月台和时段应成对出现', () => {
    const rows = [{ line_no: 2 }, { line_no: 5 }];
    const values = { expected_at: '2032-05-22T10:15', qty_2: '0', qty_5: '3.1250' };
    expect(noticePlan(values, rows).lines).toEqual([{ line_no: 5, qty: '3.1250' }]);
    expect(() => noticePlan({ ...values, qty_2: '-1' }, rows)).toThrow('第 2 行');
    expect(() => noticePlan({ ...values, dock_id: 2 }, rows)).toThrow();
    expect(() => noticePlan({ ...values, qty_5: '0' }, rows)).toThrow();
  });
});
