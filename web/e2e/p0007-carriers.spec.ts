import { expect, test } from '@playwright/test';
import { buildWarehouse, business, login, searchPick, selectWarehouse, sql, switchUser, token } from './support/console';
import { role, staff } from './support/staff';

test('库存岗按容器追溯上架与解绑，不可见无仓载具池', async ({ page }) => {
  await login(page);
  const auth = await token(page);
  const suffix = Date.now().toString(36).slice(-6).toUpperCase();
  const f = await buildWarehouse(page, auth, suffix);
  const analyst = 'use' + suffix;
  await role(page, auth, analyst, analyst, ['stock.read']);
  await staff(page, auth, analyst, analyst, { warehouses: [f.warehouseId], owners: [f.ownerId] });
  const act = (id: string, data: Record<string, unknown>) => business(page, auth, id, data);
  const scope = { warehouse_id: f.warehouseId, owner_id: f.ownerId };
  const hu_code = 'BOX' + suffix;
  const carrier_code = 'PLT' + suffix;
  const unit = await act('CAP-WEB-016', { ...scope, action: 'create', code: hu_code, hu_type: 'pallet' });
  const order_no = 'PAL' + suffix;
  await act('CAP-IN-006', { ...scope, order_no, dispatch: true,
    lines: [{ product_id: f.productId, expected_qty: '4', uom: 'EA' }] });
  const receipt = await act('CAP-IN-007', { receipt_no: 'RE' + suffix, dock_location_id: f.dock.id,
    inbound_order_id: Number(sql(`select id from inbound_order where order_no='${order_no}'`)) });
  await act('CAP-IN-008', { receipt_id: receipt.receipt_id, line_no: 1, qty: '4',
    hu_allocations: [{ hu_id: unit.hu_id, qty: '4' }] });
  await act('CAP-RES-010', { hu_code, action: 'set_hu_physical', net_weight_kg: '4', tare_weight_kg: '1',
    length_cm: '50', width_cm: '40', height_cm: '30' });
  await act('CAP-HU-009', { action: 'register', carrier_code, carrier_type: 'pallet',
    owner_id: f.ownerId, tare_weight_kg: '10' });
  await act('CAP-HU-009', { action: 'bind', carrier_code, hu_code });
  await act('CAP-PA-004', { warehouse_id: f.warehouseId });
  const task_id = Number(sql('select id from warehouse_task where warehouse_id=' + f.warehouseId));
  await act('CAP-TASK-010', { task_id, line_no: 1, qty: '4', to_location_id: f.rack.id });
  await act('CAP-PA-005', { task_id });
  await act('CAP-HU-009', { action: 'unbind', carrier_code });
  await switchUser(page, analyst);
  await page.goto('/app/reports');
  await selectWarehouse(page, f.warehouseCode);
  await page.getByRole('tab', { name: '标准经营指标' }).click();
  const tab = page.getByRole('tabpanel', { name: '标准经营指标' });
  await searchPick(page, tab.locator('.ant-select-selector').first(), 'C3OWN' + suffix);
  await tab.locator('.ant-select').filter({ has: page.getByRole('combobox', { name: '报表主题' }) }).click();
  const options = page.locator('.ant-select-item-option:visible');
  await expect(options.filter({ hasText: '货主空载具记录' })).toHaveCount(0);
  await options.filter({ hasText: '载具流转' }).click();
  await tab.getByPlaceholder('载具、容器或库位').fill(hu_code);
  await tab.getByRole('button', { name: '查看明细' }).click();
  const rows = tab.getByRole('row').filter({ hasText: carrier_code });
  await expect(rows).toHaveCount(3);
  const move = rows.filter({ hasText: '位置变化' });
  await expect(move).toContainText(f.dock.code);
  await expect(move).toContainText(f.rack.code);
  await expect(rows.filter({ hasText: '解绑' })).toContainText('空闲');
});
