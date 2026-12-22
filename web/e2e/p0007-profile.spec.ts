import { expect, test } from '@playwright/test';
import { readFileSync } from 'node:fs';
import { buildWarehouse, business, login, searchPick, selectWarehouse, sql, stockOnShelf, switchUser, token } from './support/console';
import { role, staff } from './support/staff';

const evidence = '../docs/evidence/' + (process.env.FFWMS_EVIDENCE ?? 'p0007/intelligence');

test('物料保障岗同仓核对拣货任务、已占订单、工单缺口和期间实绩', async ({ page }) => {
  test.setTimeout(180_000);
  await login(page);
  const auth = await token(page);
  const suffix = Date.now().toString(36).slice(-6).toUpperCase();
  const f = await buildWarehouse(page, auth, suffix);
  const actor = 'materials' + suffix;
  await role(page, auth, actor, '物料核对' + suffix, ['masterdata.read', 'stock.read', 'production.read',
    'outbound.read', 'inbound.read', 'task.read', 'alert.read']);
  await staff(page, auth, actor, actor, { warehouses: [f.warehouseId], owners: [f.ownerId] });
  await stockOnShelf(page, auth, f, '10', 'PF');
  const base = { warehouse_id: f.warehouseId, owner_id: f.ownerId };
  const call = (key: string, payload: Record<string, unknown>) => business(page, auth, key, payload);
  const sales = 'SALE' + suffix;
  const { order_id } = await call('CAP-OUT-001', { ...base, order_no: sales,
    staging_location_id: f.staging.id, lines: [{ product_id: f.productId, qty: '4' }] });
  await call('CAP-OUT-002', { order_id });
  await call('CAP-OUT-003', { order_id });
  const { task_no } = await call('CAP-WEB-014', { order_id, staging_location_id: f.staging.id });
  const work = 'WORK' + suffix;
  const order = await call('CAP-PROD-002', { ...base, action: 'create', order_no: work,
    required_at: new Date(Date.now() + 86400000).toISOString(), priority: 'urgent', location_id: f.staging.id,
    custody: 'wms', lines: [{ product_id: f.productId, qty: '7', uom: 'EA' }] });
  await call('CAP-PROD-002', { action: 'release', order_id: order.id, version: 1 });
  const check = () => sql('select sum(on_hand),sum(reserved),(select count(*) from stock_ledger where product_id=' +
    f.productId + ') from stock_balance where product_id=' + f.productId);
  const before = check();
  await switchUser(page, actor);
  await page.goto('/app/reports');
  await selectWarehouse(page, f.warehouseCode);
  await page.getByRole('tab', { name: '收发存与消耗' }).click();
  const tab = page.getByRole('tabpanel', { name: '收发存与消耗' });
  await searchPick(page, tab.locator('.ant-select-selector').first(), 'C3OWN' + suffix);
  await searchPick(page, tab.locator('.ant-select-selector').nth(1), f.sku);
  await tab.getByRole('button', { name: '物料档案' }).click();
  const d = page.getByRole('dialog', { name: '物料综合档案' });
  const value = (label: string) => d.getByText(label, { exact: true }).locator('xpath=ancestor::th/following-sibling::td[1]');
  await expect(value('当前可分配')).toHaveText('6.0000');
  await expect(value('当前缺口')).toHaveText('1.0000');
  await expect(value('销售未占')).toHaveText(/^0(\.0+)?$/);
  await expect(d.getByRole('link', { name: sales, exact: true })).toBeVisible();
  await expect(d.getByRole('link', { name: work, exact: true })).toBeVisible();
  await expect(d.getByRole('link', { name: String(task_no) })).toHaveAttribute('href', /tasks\?search=/);
  await page.screenshot({ path: evidence + '/material-profile.png', fullPage: true });
  const file = page.waitForEvent('download');
  await d.getByRole('button', { name: '导出档案及全部匹配来源' }).click();
  const text = readFileSync(await (await file).path(), 'utf8');
  for (const ref of [work, sales, String(task_no), f.sku]) expect(text).toContain(ref);
  const search = d.getByPlaceholder('按业务编号或到货通知筛选来源');
  await search.fill(work);
  await search.press('Enter');
  await expect(d.getByRole('link', { name: sales, exact: true })).toHaveCount(0);
  await expect(d.getByRole('link', { name: work, exact: true })).toBeVisible();
  await d.getByRole('button', { name: '查看流水' }).click();
  await expect(tab.getByRole('row').filter({ hasText: f.sku })).toHaveCount(3);
  await tab.getByRole('button', { name: '物料档案' }).click();
  await d.getByRole('link', { name: work, exact: true }).click();
  await expect(page.getByPlaceholder('搜索工单号')).toHaveValue(work);
  await expect(page.getByRole('row').filter({ hasText: work })).toHaveCount(1);
  expect(check()).toBe(before);
  const pending = 'BACK' + suffix;
  await switchUser(page, process.env.FFWMS_E2E_ADMIN ?? 'admin');
  await business(page, await token(page), 'CAP-OUT-001', { ...base, order_no: pending, staging_location_id: f.staging.id,
    lines: [{ product_id: f.productId, qty: '7' }] });
  await switchUser(page, actor);
  await page.goto('/app/alerts?kind=readiness&owner=' + f.ownerId);
  await selectWarehouse(page, f.warehouseCode);
  const main = page.locator('.ffwms-page');
  await main.getByRole('button', { name: '实时核查' }).click();
  await expect(main.getByText(/本次命中 1 项/)).toBeVisible();
  await expect(main.getByText(/尚缺 1.0000 EA/)).toBeVisible();
  await main.getByRole('link', { name: new RegExp(pending) }).click();
  await expect(page.getByRole('row').filter({ hasText: pending })).toHaveCount(1);
  expect(check()).toBe(before);
});
