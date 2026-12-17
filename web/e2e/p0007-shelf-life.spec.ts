import { expect, test } from '@playwright/test';
import { buildWarehouse, business, login, openRow, relogin, searchPick, selectWarehouse,
  sql, submitOperation, token } from './support/console';

const evidence = process.env.FFWMS_EVIDENCE
  ? '../docs/evidence/' + process.env.FFWMS_EVIDENCE : '../docs/evidence/p0007/shelf-life';

test('收货前登记批次，核对供应商、有效期和库存', async ({ page }) => {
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
  await page.goto('/app/inbound');
  await selectWarehouse(page, f.warehouseCode);
  await page.getByRole('button', { name: '新建入库单' }).click();
  const form = page.locator('.ant-modal-content');
  await form.getByLabel('入库单号').fill('ORD' + suffix);
  await searchPick(page, form.locator('.ant-select-selector').first(), 'C3OWN' + suffix);
  await searchPick(page, form.locator('.ant-select-selector').nth(1), 'LOT' + suffix);
  await form.getByPlaceholder('数量', { exact: true }).fill('7');
  await form.getByPlaceholder('批次（可选）').fill(batch);
  await form.getByLabel('最短剩余天数').fill('14');
  await submitOperation(page, /新建入库单：已完成/);
  await openRow(page, 'ORD' + suffix);
  await expect(page.getByText('14 天', { exact: true })).toBeVisible();
  await page.locator('.ant-drawer').getByRole('button', { name: /下\s*发/ }).click();
  await submitOperation(page, /下发送货单 .*：已完成/);
  await page.locator('.ant-drawer').getByRole('button', { name: '登记到货' }).click();
  await form.getByLabel('收货单号').fill(receipt);
  await searchPick(page, form.locator('.ant-select-selector').first(), f.dock.code);
  await submitOperation(page, /登记到货（入库单 .*）：已完成/);
  await page.keyboard.press('Escape');
  await page.getByRole('tab', { name: /收货单/ }).click();
  await openRow(page, receipt);
  await page.getByRole('button', { name: '登记批次' }).click();
  const modal = page.locator('.ant-modal-content');
  await expect(modal.getByLabel('批次编码')).toHaveValue(batch);
  await modal.getByLabel('供应商批次').fill('V' + suffix);
  await modal.getByLabel('生产日期').fill('2025-01-02');
  const until = sql("select ((clock_timestamp() at time zone 'Asia/Shanghai')::date+21)::text");
  await modal.getByLabel('有效期截止日').fill(until);
  await submitOperation(page, /登记新批次：已完成/);
  expect(sql('select count(*) from stock_ledger where product_id=' + product.product.id)).toBe('0');
  await page.getByRole('button', { name: '收货确认' }).click();
  await expect(modal.getByText(/剩余效期至少 14 天/)).toBeVisible();
  await expect(modal.getByLabel('批次', { exact: true })).toHaveValue(batch);
  await submitOperation(page, /收货确认（第 1 行）：已完成/);
  await page.goto('/app/inventory');
  await selectWarehouse(page, f.warehouseCode);
  const filter = page.getByPlaceholder('批次', { exact: true });
  await filter.fill(batch);
  const applied = page.waitForResponse(r => r.url().endsWith('/CAP-WEB-003')
    && r.request().method() === 'POST' && r.request().postDataJSON()?.payload?.lot_code === batch);
  await filter.press('Enter');
  expect((await applied).status()).toBe(200);
  await expect(page.locator('.ant-spin-spinning')).toHaveCount(0);
  const row = page.getByRole('row').filter({ hasText: batch });
  await expect(row).toContainText('V' + suffix);
  await expect(row).toContainText(until);
  await expect(row).toContainText('剩余 21 天');
  await expect(row).not.toContainText('历史不足');
  await page.screenshot({ animations: 'disabled', path: evidence + '/screenshots/batch.png', fullPage: true });
  expect(sql('select sum(on_hand)::int from stock_balance where product_id=' + product.product.id)).toBe('7');
  expect(errors).toEqual([]);
});
