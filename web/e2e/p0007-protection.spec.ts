import { expect, test } from '@playwright/test';
import { buildWarehouse, login, relogin, selectWarehouse, sql,
  stockOnShelf, submitOperation, token } from './support/console';

const evidence = process.env.FFWMS_EVIDENCE
  ? '../docs/evidence/' + process.env.FFWMS_EVIDENCE : '../docs/evidence/p0007/incidents';

test('库存保护按实物办理，部分与全部释放取实际切片', async ({ page }) => {
  test.setTimeout(120_000);
  const errors: string[] = [];
  page.on('response', r => { if (r.status() >= 500) errors.push(new URL(r.url()).pathname); });
  await login(page);
  const suffix = Date.now().toString(36).slice(-6).toUpperCase();
  const f = await buildWarehouse(page, await token(page), suffix);
  await relogin(page);
  await stockOnShelf(page, await token(page), f, '10');
  const stock = () => sql('select sum(on_hand)::int, sum(held)::int from stock_balance where product_id=' + f.productId);
  await page.goto('/app/inventory');
  await selectWarehouse(page, f.warehouseCode);
  const row = page.getByRole('row').filter({ hasText: f.sku });
  await row.getByRole('button', { name: '人工冻结' }).click();
  const modal = page.locator('.ant-modal-content');
  await modal.locator('.ant-select-selector').click();
  const option = (label: string) =>
    page.locator('.ant-select-dropdown:visible .ant-select-item-option').filter({ hasText: label });
  await option('货主要求').click();
  await modal.getByLabel('冻结数量').fill('6');
  await submitOperation(page, /冻结库存：已完成/);
  expect(stock()).toBe('10|6');
  await page.getByRole('tab', { name: '库存保护' }).click();
  await expect(row).toContainText('货主要求');
  await row.getByRole('button', { name: '办理解冻' }).click();
  await expect(modal.getByLabel('解冻数量')).toHaveValue('6.0000');
  await modal.getByLabel('解冻数量').fill('2');
  await submitOperation(page, /办理解冻：已完成/);
  await expect(row.getByRole('cell', { name: '4.0000', exact: true })).toBeVisible();
  await expect(row.getByRole('cell', { name: '2.0000', exact: true })).toBeVisible();
  expect(stock()).toBe('10|4');
  await row.getByRole('button', { name: '办理解冻' }).click();
  await expect(modal.getByLabel('解冻数量')).toHaveValue('4.0000');
  await submitOperation(page, /办理解冻：已完成/);
  await expect(row).toHaveCount(0);
  expect(stock()).toBe('10|0');
  await page.locator('.ant-tabs-tabpane-active .ant-select-selector').click();
  await option('已解冻').click();
  await expect(row.getByRole('cell', { name: '0.0000', exact: true })).toBeVisible();
  await expect(row.getByRole('button', { name: '办理解冻' })).toHaveCount(0);
  await page.screenshot({ animations: 'disabled', path: evidence + '/screenshots/manual.png' });
  expect(errors).toEqual([]);
});
