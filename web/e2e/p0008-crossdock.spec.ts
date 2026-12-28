import { expect, test } from '@playwright/test';
import { reviewed } from './support/review';
import { PASSWORD, switchUser, buildWarehouse, business, login, openRow, relogin, selectWarehouse,
  sql, submitOperation, token } from './support/console';

test('实收十件，匹配出库六件，撤销后全部可继续上架', async ({ page }) => {
  test.setTimeout(150_000);
  await login(page);
  const suffix = Date.now().toString(36).slice(-6).toUpperCase();
  const f = await buildWarehouse(page, await token(page), suffix);
  await relogin(page);
  const auth = await token(page);
  const common = { warehouse_id: f.warehouseId, owner_id: f.ownerId };
  const zone = await business(page, auth, 'CAP-MD-012', { action: 'create', entity: 'zone',
    code: 'XDZ' + suffix, kind: 'bulk', name: '越库周转区', warehouse_id: f.warehouseId });
  const dock = await business(page, auth, 'CAP-MD-012', { action: 'create', entity: 'location',
    code: 'XDD' + suffix, kind: 'dock', name: '越库月台', zone_id: zone.id, warehouse_id: f.warehouseId });
  const order = await business(page, auth, 'CAP-IN-006', { ...common, order_no: 'XDI' + suffix,
    dispatch: true, lines: [{ product_id: f.productId, expected_qty: '10', uom: 'EA' }] });
  const receipt = await business(page, auth, 'CAP-IN-007', {
    receipt_no: 'XDR' + suffix, inbound_order_id: order.inbound_order_id, dock_location_id: dock.id });
  await business(page, auth, 'CAP-IN-008', { receipt_id: receipt.receipt_id, line_no: 1, qty: '10' });
  const name = 'XDO' + suffix;
  await business(page, auth, 'CAP-OUT-001', { ...common, order_no: name, staging_location_id: f.staging.id,
    lines: [{ product_id: f.productId, qty: '6' }] });
  const who = 'dock' + suffix;
  async function prepare(path: string, data: Record<string, unknown>) {
    const r = await page.request.post('/v1/admin/' + path, { headers: { authorization: 'Bearer ' + auth }, data });
    expect(r.status(), path).toBe(200);
  }
  await prepare('roles', { code: who, name: who, permissions: [
    'masterdata.read', 'stock.read', 'inbound.read', 'outbound.read', 'outbound.allocate',
    'outbound.reserve', 'outbound.cancel', 'task.read', 'task.write',
  ] });
  await prepare('principals', { code: who, kind: 'user', password: PASSWORD });
  await prepare('principals/' + who + '/scopes', { warehouse_ids: [f.warehouseId], owner_ids: [f.ownerId] });
  await reviewed(page, auth, 'principals/' + who + '/roles', { role_code: who }, who, 'grant');
  await switchUser(page, who);
  await page.goto('/app/inbound/putaway');
  await selectWarehouse(page, f.warehouseCode);
  await page.getByRole('row').filter({ hasText: 'XDR' + suffix }).getByRole('checkbox').check();
  await page.getByRole('button', { name: '查找越库需求' }).click();
  await expect(page.getByText(name + ' 第 1 行')).toBeVisible();
  await page.getByRole('button', { name: '绑定并预占' }).click();
  await submitOperation(page, /绑定越库需求：已完成/);
  const pending = "select sum(qty)::int from putaway_demand where state='pending' and receipt_id=" + receipt.receipt_id;
  const reserved = 'select reserved::int from stock_balance where location_id=' + dock.id;
  expect(sql(pending)).toBe('4');
  expect(sql(reserved)).toBe('6');
  await page.goto('/app/outbound');
  await selectWarehouse(page, f.warehouseCode);
  await openRow(page, name);
  const drawer = page.locator('.ant-drawer-content');
  await drawer.getByRole('button', { name: '展开行' }).first().click();
  await drawer.getByRole('button', { name: '解除越库' }).click();
  await page.locator('.ant-modal-content input').fill('订单变更，未搬运');
  await submitOperation(page, /解除越库预占：已完成/);
  expect(sql(pending)).toBe('10');
  expect(sql(reserved)).toBe('0');
});
