import { expect, it } from 'vitest';
import { scannedSerials, suggestedReceipt } from './receiptFacts';

it('原单待收仅去除小数末尾零，零余量不再建议收货', () => {
  expect(suggestedReceipt('6.0000')).toBe('6');
  expect(suggestedReceipt('100')).toBe('100');
  expect(suggestedReceipt('9007199254740993.0120')).toBe('9007199254740993.012');
  expect(suggestedReceipt('0.0000')).toBe('');
  expect(suggestedReceipt()).toBe('');
});

it('保留扫描顺序和重复项供服务端逐件核实', () => {
  expect(scannedSerials(' A \r\n\nB\nA')).toEqual(['A', 'B', 'A']);
  expect(scannedSerials(undefined)).toBeUndefined();
});
