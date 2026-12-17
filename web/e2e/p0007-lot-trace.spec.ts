import { expect, test } from '@playwright/test';
import { buildWarehouse, business, login, relogin, searchPick, selectWarehouse,
  token } from './support/console';

const evidence = process.env.FFWMS_EVIDENCE
  ? '../docs/evidence/' + process.env.FFWMS_EVIDENCE : '../docs/evidence/p0007/lot-trace';

test('按供应商批号定位当前实物、库存流转及收货原单', async ({ page }) => {
  test.setTimeout(150_000);
  const errors: string[] = [];
  page.on('response', r => { if (r.status() >= 500) errors.push(new URL(r.url()).pathname); });
  await login(page);
  const suffix = Date.now().toString(36).slice(-6).toUpperCase();
  const f = await buildWarehouse(page, await token(page), suffix);
  await relogin(page);
  const auth = await token(page);
  const batch = 'B' + suffix;
  const receipt = 'EXP' + suffix;
  const product = await business(page, auth, 'CAP-MD-013', {
    action: 'create', sku: 'LOT' + suffix, name: '批次物料', uom: 'EA',
    owner_id: f.ownerId, batch_tracked: true, unit_net_weight_kg: '0.5',
  }) as { product: { id: number } };
  await business(page, auth, 'CAP-MD-011', {
    action: 'create_lot', product_id: product.product.id, code: batch, supplier_lot: 'REF' + suffix,
  });
  const order = await business(page, auth, 'CAP-IN-006', {
    order_no: 'ORD' + suffix, warehouse_id: f.warehouseId, owner_id: f.ownerId, dispatch: true,
    lines: [{ product_id: product.product.id, expected_qty: '7', uom: 'EA' }],
  });
  const arrival = await business(page, auth, 'CAP-IN-007', {
    receipt_no: receipt, inbound_order_id: order.inbound_order_id, dock_location_id: f.dock.id,
  });
  await business(page, auth, 'CAP-IN-008', { receipt_id: arrival.receipt_id, line_no: 1, qty: '7', lot_code: batch });
  await page.goto('/app/inventory');
  await selectWarehouse(page, f.warehouseCode);
  await page.getByRole('tab', { name: '批次追溯' }).click();
  const pane = page.getByRole('tabpanel', { name: '批次追溯' });
  await searchPick(page, pane.locator('.ant-select-selector').first(), 'C3OWN' + suffix);
  await pane.getByPlaceholder('物料编码、批号或供应商批号').fill('REF' + suffix);
  await pane.getByRole('button', { name: '查询批次' }).click();
  await pane.getByRole('row').filter({ hasText: batch }).getByText('追溯流向').click();
  const drawer = page.locator('.ant-drawer-content').first();
  await expect(drawer.getByRole('row').filter({ hasText: f.dock.code })).toContainText('7.0000 EA');
  await drawer.getByRole('tab', { name: '库存流转' }).click();
  await expect(drawer.getByRole('row').filter({ hasText: f.dock.code })).toContainText('收货');
  await drawer.getByRole('tab', { name: '收货来源' }).click();
  const source = drawer.getByRole('row').filter({ hasText: receipt });
  await expect(source).toContainText('7.0000 EA');
  await page.screenshot({ animations: 'disabled', path: evidence + '/screenshots/lot-trace.png', fullPage: true });
  await source.getByText('ORD' + suffix).click();
  await expect(page.getByText('追溯入库原单')).toBeVisible();
  await expect(page.locator('.ant-drawer-content').last()).toContainText('单据状态');
  expect(errors).toEqual([]);
});
