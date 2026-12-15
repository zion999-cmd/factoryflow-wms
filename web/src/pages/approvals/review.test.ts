import { describe, expect, it } from 'vitest';
import { canRelease } from './review';

describe('业务下达入口', () => {
  it('首次下达必须使用当前有效批准', () => {
    for (const state of ['pending', 'stale', 'invalidated', 'rejected', 'withdrawn', 'unsubmitted', 'unknown']) {
      expect(canRelease({ required: true, state }, true)).toBe(false);
    }
    expect(canRelease({ required: true, state: 'approved' }, true)).toBe(true);
  });
  it('直接下达和已经下达的补分配保留合法入口', () => {
    expect(canRelease({ required: false, state: 'unsubmitted' }, true)).toBe(true);
    expect(canRelease({ required: true, state: 'executed' }, true)).toBe(true);
    expect(canRelease({ required: true, state: 'stale' }, false)).toBe(true);
  });
});
