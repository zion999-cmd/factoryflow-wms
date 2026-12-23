import { expect, test } from '@playwright/test';
import { buildWarehouse, business, login, relogin, searchPick, selectWarehouse, sql,
  submitOperation, token } from './support/console';

test('在库按序列送检并核对单件位置与流水', async ({ page }) => {
  test.setTimeout(150_000);
  await login(page);
  const suffix = Date.now().toString(36).slice(-6).toUpperCase();
  const f = await buildWarehouse(page, await token(page), suffix);
  await relogin(page);
  const auth = await token(page);
  const serial = 'SN' + suffix;
  const sku = 'ONE' + suffix;
  const product = await business(page, auth, 'CAP-MD-013', {
    action: 'create', sku, name: '单件追踪', uom: 'EA', serial_controlled: true,
    owner_id: f.ownerId, unit_net_weight_kg: '0.5',
  }) as { product: { id: number } };
  const order = await business(page, auth, 'CAP-IN-006', {
    order_no: 'ORD' + suffix, warehouse_id: f.warehouseId, owner_id: f.ownerId, dispatch: true,
    lines: [{ product_id: product.product.id, expected_qty: '1', uom: 'EA' }],
  });
  const arrival = await business(page, auth, 'CAP-IN-007', {
    receipt_no: 'REC' + suffix, inbound_order_id: order.inbound_order_id, dock_location_id: f.dock.id,
  });
  await business(page, auth, 'CAP-IN-008', {
    receipt_id: arrival.receipt_id, line_no: 1, qty: '1', serials: [serial],
  });
  await page.goto('/app/inventory');
  await selectWarehouse(page, f.warehouseCode);
  await page.getByRole('row').filter({ hasText: serial }).getByRole('button', { name: '转待检' }).click();
  await page.getByLabel('送检原因').fill('包装受潮复验');
  await submitOperation(page, /在库送检：已完成/);
  const pid = product.product.id;
  expect(sql(`select i.quality_status, b.on_hand::int from stock_balance b join inventory_identity i
    on i.id=b.identity_id where i.product_id=${pid} and b.on_hand>0`)).toBe('QUARANTINE|1');
  expect(sql(`select count(*) from quality_transition where product_id=${pid}
    and qty=1 and reason='包装受潮复验'`)).toBe('1');
  await page.getByRole('tab', { name: '序列追溯' }).click();
  const pane = page.getByRole('tabpanel', { name: '序列追溯' });
  await searchPick(page, pane.locator('.ant-select-selector').first(), 'C3OWN' + suffix);
  await pane.getByPlaceholder('输入完整序列号').fill(serial);
  await pane.getByRole('button', { name: '查询序列' }).click();
  const rows = pane.getByRole('row').filter({ hasText: sku });
  await expect(rows).toHaveCount(3);
  await expect(rows.filter({ hasText: '质量转换' })).toHaveCount(2);
  await expect(rows.filter({ hasText: '收货' })).toHaveCount(1);
  if (process.env.FFWMS_EVIDENCE) await page.screenshot({ fullPage: true,
    path: '../docs/evidence/' + process.env.FFWMS_EVIDENCE + '/screenshots/serial.png' });
});
