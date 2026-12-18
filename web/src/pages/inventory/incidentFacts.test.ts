import { describe, expect, it } from 'vitest';
import { visibleActions } from './incidentFacts';

const row = { state: 'investigated', allowed: ['restore', 'scrap', 'reject'], reporter: '王',
  responsible: '李', history: [{ action: 'investigate', actor: '陈', version: 2,
    at: '2026-12-18', note: '已查验', evidence: '签收单' }] };

describe('异常经办与独立判定', () => {
  it('登记人、调查人和当前责任人均不可判定', () => {
    for (const actor of ['王', '陈', '李']) expect(visibleActions(row, actor, false, true)).toEqual([]);
    expect(visibleActions(row, '黄', false, true)).toEqual(row.allowed);
  });
  it('待换装只允许原责任人实作，其他有判定权的人可以退回', () => {
    const next = { ...row, state: 'repack', allowed: ['package', 'reject'] };
    expect(visibleActions(next, '李', true, true)).toEqual(['package']);
    expect(visibleActions(next, '黄', true, true)).toEqual(['reject']);
  });
  it('已核销需单独确认实物处置，结案后不可再接手', () => {
    expect(visibleActions({ ...row, state: 'posted', allowed: ['dispose'] }, '李', true, true)).toEqual(['dispose']);
    expect(visibleActions({ ...row, state: 'closed', allowed: [] }, '陈', true, true)).toEqual([]);
  });
});
