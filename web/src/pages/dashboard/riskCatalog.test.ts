import { expect, test } from 'vitest';
import { allowedDesks, topics } from './riskCatalog';

test('岗位视角不额外授予来源读权', () => {
  const roles = allowedDesks(ps => ps.every(p => p === 'task.read'));
  expect(roles.some(r => r.label === '班组长')).toBe(true);
  expect(roles.flatMap(r => r.entries).every(t => t.value === 'tasks')).toBe(true);
  expect(allowedDesks(() => false)).toHaveLength(0);
  const all = allowedDesks(() => true);
  expect(all).toHaveLength(7);
  expect(new Set(all.flatMap(r => r.entries))).toEqual(new Set(topics));
});
