import { describe, expect, it } from 'vitest';
import { DELIVERED_STAGES, NAV_ITEMS } from './navigation';

describe('navigation model', () => {
  it('marks exactly the delivered stages', () => {
    const delivered = NAV_ITEMS.filter((item) => item.stage === 'P0006.1').map((item) => item.key);
    expect(delivered).toEqual(['dashboard', 'masterdata', 'approvals', 'admin']);
    // P0006.2 delivers the Warehouse Designer; nothing else moves.
    const designer = NAV_ITEMS.filter((item) => item.stage === 'P0006.2').map((item) => item.key);
    expect(designer).toEqual(['designer']);
    // P0006.3 delivers the operational consoles; the route is real, so the module is delivered.
    const console_ = NAV_ITEMS.filter((item) => item.stage === 'P0006.3').map((item) => item.key);
    expect(console_).toEqual(['inbound', 'putaway', 'inspection', 'inventory', 'outbound', 'tasks',
      'operations', 'counting', 'reverse', 'strategy', 'reports']);
    expect(DELIVERED_STAGES).toEqual(['P0006.1', 'P0006.2', 'P0006.3']);
  });

  it('keeps every delivered module behind a read permission', () => {
    // A module the user cannot read would render an empty screen; visibility follows the served
    // permission list, and the server still decides access on every request.
    for (const item of NAV_ITEMS.filter((row) => row.stage === 'P0006.3')) {
      expect(item.permission).toBeTruthy();
    }
  });

  it('gives every planned module an explicit later stage', () => {
    for (const item of NAV_ITEMS) {
      expect(['P0006.1', 'P0006.2', 'P0006.3', 'P0006.4', 'P0006.5']).toContain(item.stage);
    }
  });
});
