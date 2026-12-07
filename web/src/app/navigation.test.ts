import { describe, expect, it } from 'vitest';
import { NAV_ITEMS } from './navigation';

describe('navigation model', () => {
  it('only marks P0006.1 modules as delivered in this stage', () => {
    const delivered = NAV_ITEMS.filter((item) => item.stage === 'P0006.1').map((item) => item.key);
    expect(delivered).toEqual(['dashboard', 'masterdata', 'approvals', 'admin']);
  });

  it('gives every planned module an explicit later stage', () => {
    for (const item of NAV_ITEMS) {
      expect(['P0006.1', 'P0006.2', 'P0006.3', 'P0006.4', 'P0006.5']).toContain(item.stage);
    }
  });
});
