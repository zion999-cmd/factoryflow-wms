import { expect, test } from '@playwright/test';
import { buildWarehouse, login, relogin, searchPick, selectWarehouse,
  sql, stockOnShelf, submitOperation, token } from './support/console';

const evidence = process.env.FFWMS_EVIDENCE
  ? '../docs/evidence/' + process.env.FFWMS_EVIDENCE : '../docs/evidence/p0007/production';

test('登记生产工单、核对缺口、下达后只读测算插单影响', async ({ page }) => {
  test.setTimeout(150_000);
  const errors: string[] = [];
  page.on('response', r => { if (r.status() >= 500) errors.push(new URL(r.url()).pathname); });
  await login(page);
  const suffix = Date.now().toString(36).slice(-6).toUpperCase();
  const f = await buildWarehouse(page, await token(page), suffix);
  await relogin(page);
  await stockOnShelf(page, await token(page), f, '10');
  const ledger = () => sql('select count(*) from stock_ledger where product_id=' + f.productId);
  const count = ledger();
  const work = 'WO' + suffix;
  await page.goto('/app/production');
  await selectWarehouse(page, f.warehouseCode);
  await page.getByRole('button', { name: '登记生产需求' }).click();
  const form = page.locator('.ant-modal-content');
  await form.getByLabel('工单号').fill(work);
  const selectors = form.locator('.ant-select-selector');
  await searchPick(page, selectors.nth(0), 'C3OWN' + suffix);
  await searchPick(page, selectors.nth(1), f.rack.code);
  await form.locator('input[type="datetime-local"]').fill('2030-06-20T08:00');
  await selectors.nth(3).click();
  await page.locator('.ant-select-dropdown:visible .ant-select-item-option').filter({ hasText: '仓库管理线边库存' }).click();
  await searchPick(page, selectors.nth(4), f.sku);
  await form.getByPlaceholder('需求数量').fill('7');
  await submitOperation(page, /登记生产需求：已完成/);
  await page.getByRole('button', { name: work }).click();
  const drawer = page.locator('.ant-drawer-content:visible');
  await expect(drawer.getByText('当前可齐套')).toBeVisible();
  await drawer.getByRole('button', { name: '下达生产需求' }).click();
  await submitOperation(page, /下达生产需求：已完成/);
  await expect(drawer.getByText('已下达', { exact: true })).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(drawer).toHaveCount(0);
  await page.getByRole('button', { name: '突发需求测算' }).click();
  await searchPick(page, drawer.locator('.ant-select-selector').first(), 'C3OWN' + suffix);
  await drawer.locator('input[type="datetime-local"]').fill('2030-06-20T07:00');
  await searchPick(page, drawer.locator('.ant-select-selector').last(), f.sku);
  await drawer.getByPlaceholder('需求数量').fill('6');
  await drawer.getByRole('button', { name: '只读测算' }).click();
  await expect(drawer.getByText('当前有缺口')).toBeVisible();
  const facts = drawer.getByRole('row').filter({ hasText: f.sku }).locator('td');
  await expect(facts.nth(3)).toHaveText('3.0000');
  await expect(facts.nth(10)).toHaveText('3.0000');
  expect(ledger()).toBe(count);
  expect(sql('select count(*) from production_order where warehouse_id=' + f.warehouseId)).toBe('1');
  await page.screenshot({ animations: 'disabled', path: evidence + '/screenshots/coverage.png', fullPage: true });
  expect(errors).toEqual([]);
});
