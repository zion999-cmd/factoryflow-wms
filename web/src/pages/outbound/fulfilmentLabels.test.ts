import { expect, it } from 'vitest';
import { duration, reasonOptions } from './fulfilmentLabels';

it('区分没有预占、刚发生与长时间占用', () => {
  expect(duration(null)).toBe('无占用');
  expect(duration(0)).toBe('不足 1 分钟');
  expect(duration(60)).toBe('1 分钟');
  expect(duration(90060)).toBe('25 小时 1 分钟');
});

it('只有活动原因可解除', () => {
  expect(reasonOptions(null).some(option => option.value === 'resolved')).toBe(false);
  expect(reasonOptions('transport')).toContainEqual({ value: 'resolved', label: '已解除' });
});
