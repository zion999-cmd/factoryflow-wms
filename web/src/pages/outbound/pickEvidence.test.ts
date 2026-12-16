import { expect, it } from 'vitest';
import { pendingPicks } from './pickEvidence';

it('分次确认只列未处理行，保留真实行号', () => {
  const lines = ['posted', 'confirmed', 'in_progress', 'cancelled', 'pending'].map((state, index) => ({
    line_no: index + 1, state, sku: 'A', name: '样件', uom: 'EA', product_id: 5,
  }));
  expect(pendingPicks(lines).map(line => line.line_no)).toEqual([3, 5]);
});
