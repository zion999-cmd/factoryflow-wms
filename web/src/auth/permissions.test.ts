import { describe, expect, it } from 'vitest';
import { canAll, canAny } from './permissions';

describe('permission hints', () => {
  it('checks the server-provided permission list only', () => {
    expect(canAny(['stock.read'], ['stock.read', 'task.read'])).toBe(true);
    expect(canAll(['stock.read'], ['stock.read', 'task.read'])).toBe(false);
    expect(canAll(['stock.read', 'task.read'], ['stock.read', 'task.read'])).toBe(true);
  });
});
