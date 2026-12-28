import { expect, test } from 'vitest';
import { rememberScope, restoredScope } from './active-scope';

test('同一会话按可选记录恢复，两维均需重新授权，切换账号或退出后清除', () => {
  const first = { id: 1, code: 'A', name: '一厂' };
  const last = { id: 2, code: 'B', name: '二厂' };
  const user = { session_id: 's1', principal_id: 'u1', warehouses: [first,last], owners: [first,last] };
  const initial = { warehouseId: 1, ownerId: null };
  const chosen = { warehouseId: 2, ownerId: 2 };
  rememberScope(user, chosen);
  expect(restoredScope(user)).toEqual(chosen);
  expect(restoredScope({ ...user, session_id: 's2' })).toEqual(initial);
  expect(restoredScope({ ...user, principal_id: 'u2' })).toEqual(initial);
  expect(restoredScope({ ...user, warehouses: [first], owners: [first] })).toEqual(initial);
  expect(restoredScope({ ...user, owners: [] })).toEqual({ ...chosen, ownerId: null });
  rememberScope(null);
  expect(restoredScope(user)).toEqual(initial);
});
