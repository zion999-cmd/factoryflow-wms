import { expect, test } from '@playwright/test';
import { buildWarehouse, login, searchPick, selectWarehouse, sql, stockOnShelf, switchUser, token } from './support/console';
import { role, staff } from './support/staff';

const evidence = '../docs/evidence/' + (process.env.FFWMS_EVIDENCE ?? 'p0007/alerts');

test('库存主管发布安全量规则，责任人核实补入后复查解除', async ({ page }) => {
  page.setDefaultTimeout(18000);
  await login(page);
  const auth = await token(page);
  const suffix = Date.now().toString(36).slice(-6).toUpperCase();
  const f = await buildWarehouse(page, auth, suffix);
  const lead = 'lead' + suffix;
  const worker = 'risk' + suffix;
  for (const code of [lead, worker]) {
    await role(page, auth, code, code, ['stock.read', 'alert.read',
      ...(code === lead ? ['alert.scan', 'alert.configure'] : ['alert.handle'])]);
    await staff(page, auth, code, code, { warehouses: [f.warehouseId], owners: [f.ownerId] });
  }
  await switchUser(page, lead);
  await page.goto('/app/alerts');
  await selectWarehouse(page, f.warehouseCode);
  const main = page.locator('.ffwms-page');
  await searchPick(page, main.locator('.ant-select-selector').first(), 'C3OWN' + suffix);
  await searchPick(page, main.locator('.ant-select-selector').nth(2), f.sku);
  await expect(main.getByText('尚未发布规则')).toBeVisible();
  await main.getByLabel('核查阈值').fill('5');
  await main.getByRole('button', { name: '实时核查' }).click();
  await expect(main.getByText(/本次命中 1 项/)).toBeVisible();
  await main.getByRole('button', { name: '配置规则' }).click();
  await searchPick(page, main.locator('.ant-select').filter({ hasText: '搜索责任人' }).first(), worker);
  await main.getByPlaceholder('变更原因').fill('本仓最低可用量');
  await main.getByRole('button', { name: '预览影响' }).click();
  await expect(main.getByText(/当前命中 1 项/)).toBeVisible();
  await main.getByRole('button', { name: '确认发布' }).click();
  await main.getByRole('button', { name: '执行规则检查' }).click();
  await expect(main.getByRole('button', { name: '处理记录' })).toHaveCount(1);
  await page.screenshot({ path: evidence + '/alert-created.png', fullPage: true });
  const count = () => sql('select count(*) from stock_ledger where product_id=' + f.productId);
  expect(count()).toBe('0');
  await switchUser(page, worker);
  await selectWarehouse(page, f.warehouseCode);
  await searchPick(page, main.locator('.ant-select-selector').nth(1), 'C3OWN' + suffix);
  await expect(main.getByRole('row').filter({ hasText: f.sku })).toContainText('低于安全量');
  await main.getByRole('link', { name: '核对处置' }).click();
  await expect(main.getByRole('button', { name: '配置规则' })).toHaveCount(0);
  await main.getByRole('button', { name: '处理记录' }).click();
  await main.getByPlaceholder('业务凭据和处理说明').fill('通知收货并复核');
  await main.getByRole('button', { name: '登记处理' }).click();
  await expect(main.getByText('待复查', { exact: true }).first()).toBeVisible();
  await main.getByRole('button', { name: '处理记录' }).click();
  await main.getByPlaceholder('业务凭据和处理说明').fill('核对上架');
  await main.getByRole('button', { name: '复查解除' }).click();
  await expect(main.getByText(/请先登记处理结果并核实风险已消除/)).toBeVisible();
  expect(count()).toBe('0');
  const receiving = await page.context().browser()!.newPage({ baseURL: new URL(page.url()).origin });
  try {
    await login(receiving);
    await stockOnShelf(receiving, await token(receiving), f, '6', 'ALT');
  } finally { await receiving.close(); }
  expect(count()).toBe('3');
  await main.getByRole('button', { name: '复查解除' }).click();
  await expect(main.getByRole('button', { name: '处理记录' })).toHaveCount(0);
  await main.getByText('查看已解除').click();
  await main.getByRole('button', { name: '处理记录' }).click();
  await expect(main.getByText('通知收货并复核')).toBeVisible();
  await expect(main.getByText('核对上架', { exact: true })).toBeVisible();
  await page.screenshot({ path: evidence + '/alert-closed.png', fullPage: true });
  expect(count()).toBe('3');
});

test('班组长按当日任务核查人员负荷，不能越权看库存', async ({ page }) => {
  await login(page);
  const auth = await token(page);
  const suffix = Date.now().toString(36).slice(-6).toUpperCase();
  const f = await buildWarehouse(page, auth, suffix);
  const user = 'team' + suffix;
  await role(page, auth, user, user, ['task.read', 'alert.read']);
  await staff(page, auth, user, user, { warehouses: [f.warehouseId], owners: [f.ownerId] });
  await stockOnShelf(page, auth, f, '4', 'TEAM');
  await switchUser(page, user);
  await selectWarehouse(page, f.warehouseCode);
  const main = page.locator('.ffwms-page');
  await main.locator('.ant-select-selector').first().click();
  await page.locator('.ant-select-dropdown:visible .ant-select-item-option').filter({ hasText: '班组长' }).click();
  await searchPick(page, main.locator('.ant-select-selector').nth(1), 'C3OWN' + suffix);
  await expect(main.getByText('安全库存不足', { exact: true })).toHaveCount(0);
  await main.getByRole('button', { name: '今日人员负荷' }).click();
  const panel = page.locator('.ant-drawer-content');
  await expect(panel.getByText('按人员', { exact: true })).toBeVisible();
  await expect(panel.getByRole('row').filter({ hasText: '100.00' })).toHaveCount(1);
  await panel.getByRole('button', { name: '查看明细' }).click();
  await expect(panel.getByRole('row').filter({ hasText: '上架' })).toHaveCount(1);
  await page.screenshot({ path: evidence + '/team.png', fullPage: true });
});
