import { expect, test } from '@playwright/test';
import { buildWarehouse, login, selectWarehouse, sql, stockOnShelf, switchUser, token } from './support/console';
import { role, staff } from './support/staff';

const evidence = '../docs/evidence/' + (process.env.FFWMS_EVIDENCE || 'p0007/operations');

test('收货岗位扫码、打印、补打与审计，库存不动', async ({ page }) => {
  await login(page);
  const auth = await token(page);
  const suffix = Date.now().toString(36).slice(-6).toUpperCase();
  const fixture = await buildWarehouse(page, auth, suffix);
  const actor = 'print' + suffix;
  await role(page, auth, actor, '收货打印' + suffix,
    ['inbound.read', 'masterdata.read', 'task.read', 'task.print']);
  await staff(page, auth, actor, actor, { warehouses: [fixture.warehouseId], owners: [fixture.ownerId] });
  await stockOnShelf(page, auth, fixture, '6', 'PRT');
  const ledger = () => sql(`select count(*) from stock_ledger where warehouse_id=${fixture.warehouseId}`);
  const before = ledger();
  expect(Number(before)).toBeGreaterThan(0);
  await switchUser(page, actor);
  await page.addInitScript(() => {
    window.addEventListener('beforeprint', () => {
      const active = document.querySelector('body > .ff-print-job');
      if (window.parent !== window && document.body.children.length === 1 &&
          active?.querySelector('svg') && active.querySelector('tbody')) {
        const body = window.parent.document.body;
        body.dataset.jobs = String(Number(body.dataset.jobs || '0') + 1);
      }
    });
  });
  await page.goto('/app/operations');
  await selectWarehouse(page, fixture.warehouseCode);
  await page.getByRole('tab', { name: '标签与单据' }).click();
  const input = page.getByPlaceholder('扫码或输入业务编号');
  await input.fill(`FF1:location:${fixture.warehouseCode}:${encodeURIComponent(fixture.rack.code)}`);
  await input.press('Enter');
  await expect(page.getByRole('row').filter({ hasText: fixture.rack.code })).toHaveCount(1);
  await page.getByRole('button', { name: /预\s*览/ }).click();
  const sheet = page.locator('.ff-print-sheet');
  await expect(sheet).toContainText(fixture.rack.code);
  await expect(sheet.locator('svg')).toBeVisible();
  await page.locator('.ant-select').filter({ has: page.getByLabel('打印内容') }).last().click();
  await page.locator('.ant-select-item-option').filter({ hasText: '收货单' }).click();
  await input.fill(`C3PRTR${suffix}`);
  await input.press('Enter');
  await page.getByRole('button', { name: /预\s*览/ }).click();
  await expect(sheet).toContainText(fixture.sku);
  await expect(sheet).toContainText(/实收 6(\.0+)? EA/);
  await page.getByPlaceholder('填写打印用途').fill('收货交接');
  await page.getByRole('button', { name: '登记并打印' }).click();
  await expect(page.locator('body')).toHaveAttribute('data-jobs', '1');
  await expect(sheet).toContainText('第 2 次请求');
  await page.getByPlaceholder('填写补打原因').fill('纸张破损重新交接');
  await expect(page.getByRole('button', { name: '登记并补打' })).toBeEnabled();
  await page.screenshot({ path: evidence + '/receipt-reprint.png', fullPage: true });
  await page.getByRole('button', { name: '登记并补打' }).click();
  await expect(page.locator('body')).toHaveAttribute('data-jobs', '2');
  await expect(sheet).toContainText('第 3 次请求');
  expect(sql(`select count(*) from audit_event where actor_id='${actor}'
    and action='operations.print_requested' and entity_type='print_receipt'`)).toBe('2');
  expect(ledger()).toBe(before);
});
