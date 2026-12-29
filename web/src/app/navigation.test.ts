import { describe, expect, it } from 'vitest';
import { NAV_GROUPS, NAV_ITEMS } from './navigation';

/**
 * The sidebar is the product's table of contents: every entry must be a working screen that the
 * server can actually serve. These invariants are what keep a placeholder out of it.
 */
describe('navigation model', () => {
  it('lists no planned or placeholder entries', () => {
    for (const item of NAV_ITEMS) {
      expect(item.path.startsWith('/'), `${item.key} has a real route`).toBe(true);
      expect(item.label.length, `${item.key} has a label`).toBeGreaterThan(0);
    }
    // every operational module is real, so the console entries are all present
    expect(NAV_ITEMS.map((item) => item.key)).toEqual([
      'dashboard', 'alerts', 'configuration', 'masterdata', 'designer', 'definitions', 'quality-rules', 'partners', 'onboarding',
      'inbound', 'putaway', 'inspection', 'incidents', 'inventory',
      'outbound', 'production', 'tasks', 'operations', 'counting', 'reverse', 'strategy', 'reports',
      'approvals', 'integration', 'admin',
    ]);
  });

  it('keeps the warehouse quality page with the quality operator', () => {
    expect(NAV_ITEMS.find(r => r.key === 'quality-rules')).toMatchObject({
      permission:'return.quality',path:'/config/quality',group:'configuration',
    });
  });

  it('keeps every business module behind a read permission', () => {
    // A module the user cannot read would render an empty screen; visibility follows the served
    // permission list, and the server still decides access on every request.
    const withoutPermission = NAV_ITEMS.filter(
      (item) => !['dashboard', 'approvals'].includes(item.key),
    ).filter((item) => !item.permission);
    expect(withoutPermission).toEqual([]);
  });

  it('gives every entry a group that is shown in the sidebar', () => {
    const groups = new Set(NAV_GROUPS.map((group) => group.key));
    for (const item of NAV_ITEMS) {
      expect(groups.has(item.group), `${item.key} belongs to a visible group`).toBe(true);
    }
    for (const group of NAV_GROUPS) {
      expect(NAV_ITEMS.some((item) => item.group === group.key),
        `group ${group.key} is not empty`).toBe(true);
    }
  });
});
