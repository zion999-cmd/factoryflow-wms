import { expect, it } from 'vitest';
import { phaseOf } from './ApprovalAction';

it('审批结论保留，范围或在途实绩变化后不得继续执行', () => {
  expect(phaseOf('approved', true)).toBe('approved');
  expect(phaseOf('approved', false)).toBe('incomplete');
  expect(phaseOf('requested', false)).toBe('requested');
  expect(phaseOf('consumed', false)).toBe('consumed');
});
