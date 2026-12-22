import { expect, test } from '@playwright/test';
import { buildWarehouse, business, login, searchPick, selectWarehouse, sql, stockOnShelf, switchUser, token } from './support/console';
import { role, staff } from './support/staff';

const evidence = '../docs/evidence/' + (process.env.FFWMS_EVIDENCE ?? 'p0007/intelligence');

test('物料保障岗比较突发客户和生产需求，不改变原工单或占用', async ({ page }) => {
  await login(page);
  const auth = await token(page);
  const suffix = Date.now().toString(36).slice(-6).toUpperCase();
  const f = await buildWarehouse(page, auth, suffix);
  const actor = 'supply' + suffix;
  await role(page, auth, actor, '物料保障' + suffix, ['masterdata.read', 'stock.read', 'production.read',
    'outbound.read', 'inbound.read', 'task.read']);
  await staff(page, auth, actor, actor, { warehouses: [f.warehouseId], owners: [f.ownerId] });
  await stockOnShelf(page, auth, f, '10', 'S');
  const due = new Date(Date.now() + 86400000).toISOString();
  const work = 'WORK' + suffix;
  const order = await business(page, auth, 'CAP-PROD-002', { action: 'create', warehouse_id: f.warehouseId,
    owner_id: f.ownerId, order_no: work, required_at: due, priority: 'urgent', location_id: f.staging.id,
    custody: 'wms', lines: [{ product_id: f.productId, qty: '7', uom: 'EA' }] });
  await business(page, auth, 'CAP-PROD-002', { action: 'release', order_id: order.id, version: 1 });
  const check = () => sql('select sum(on_hand),sum(reserved),(select count(*) from stock_ledger where product_id=' +
    f.productId + '),(select version from production_order where id=' + order.id + ') from stock_balance where product_id=' + f.productId);
  const original = check();
  await switchUser(page, actor);
  await page.goto('/app/reports');
  await selectWarehouse(page, f.warehouseCode);
  await page.getByRole('tab', { name: '分时供需测算' }).click();
  const tab = page.getByRole('tabpanel', { name: '分时供需测算' });
  await searchPick(page, tab.locator('.ant-select-selector').first(), 'C3OWN' + suffix);
  const time = new Date(Date.now() + 3 * 86400000);
  await tab.locator('input[type=datetime-local]').fill(time.toISOString().slice(0, 16));
  await searchPick(page, tab.locator('.ant-select-selector').nth(1), f.sku);
  await tab.getByPlaceholder('需求数量').fill('6');
  await tab.getByPlaceholder('情景安全线（可选）').fill('3');
  await tab.getByRole('button', { name: '只读测算' }).click();
  await expect(tab.getByText('未提供展开用料，齐套未知')).toBeVisible();
  await expect(tab.getByText(work)).toBeVisible();
  await expect(tab.getByText('待补成品', { exact: true }).locator('xpath=ancestor::th/following-sibling::td[1]')).toHaveText('3.0000');
  await page.screenshot({ path: evidence + '/supply.png', fullPage: true });
  await tab.getByText('突发生产需求').click();
  await expect(tab.getByText(work)).toHaveCount(0);
  await searchPick(page, tab.locator('.ant-select-selector').nth(1), f.sku);
  await tab.getByPlaceholder('需求数量').fill('3');
  await tab.getByRole('button', { name: '只读测算' }).click();
  await expect(tab.getByText('现有物料齐套')).toBeVisible();
  await expect(tab.getByText(work)).toBeVisible();
  expect(check()).toBe(original);
});
