import { expect, test } from 'vitest';
import { allowed, valueOf, type Message } from './model';

test('操作区分首次执行、业务同步、库存复查和终态', () => {
  const row = (state: string) => ({ state }) as Message;
  expect(allowed(row('failed'), 'supply')).toEqual(['process', 'reject']);
  expect(allowed(row('executed'), 'production')).toEqual(['refresh']);
  expect(allowed(row('disputed'), 'snapshot')).toEqual(['resolve']);
  expect(allowed(row('executed'), 'device')).toEqual([]);
  for (const s of ['rejected', 'resolved']) expect(allowed(row(s), 'supply')).toEqual([]);
});

test('保留编码、前导零、小数和未知事实', () => {
  expect(valueOf('material', 'draft')).toBe('draft');
  expect(valueOf('state', 'draft')).toBe('草稿');
  expect(valueOf('line_ref', '001')).toBe('001');
  expect(valueOf('actual_qty', null)).toBe('—');
  expect(valueOf('actual_qty', '0.0000')).toBe('0.0000');
});
