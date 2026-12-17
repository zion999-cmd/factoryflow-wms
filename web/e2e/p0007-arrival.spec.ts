import { expect, test } from '@playwright/test';
import { buildWarehouse, business, login, openRow, relogin, searchPick, selectWarehouse,
  sql, submitOperation, token } from './support/console';
import { localDateTime } from '../src/pages/inbound/arrivalFacts';

const evidence = process.env.FFWMS_EVIDENCE
  ? '../docs/evidence/' + process.env.FFWMS_EVIDENCE : '../docs/evidence/p0007/arrival';

test('原单预告后预约月台，实到未入账，分车核收后从预约追溯', async ({ page }) => {
  test.setTimeout(180_000);
  const errors: string[] = [];
  page.on('response', response => {
    if (response.status() >= 500) errors.push(new URL(response.url()).pathname);
  });
  await login(page);
  const suffix = Date.now().toString(36).slice(-6).toUpperCase();
  const f = await buildWarehouse(page, await token(page), suffix);
  await relogin(page);
  const order = 'DOCK' + suffix;
  const notice = 'ASN' + suffix;
  const receipt = 'ARR' + suffix;
  await business(page, await token(page), 'CAP-IN-006', {
    order_no: order, warehouse_id: f.warehouseId, owner_id: f.ownerId, dispatch: true,
    lines: [{ product_id: f.productId, expected_qty: '10', uom: 'EA' }],
  });
  await page.goto('/app/inbound');
  await selectWarehouse(page, f.warehouseCode);
  await openRow(page, order);
  await page.getByRole('button', { name: '新建到货通知' }).click();
  const modal = page.locator('.ant-modal-content');
  const then = (hours: number) => localDateTime(new Date(Date.now() + hours * 3600_000).toISOString());
  await modal.getByLabel('到货通知号').fill(notice);
  await modal.getByLabel('预计到达时间').fill(then(25));
  await modal.getByLabel(/本车数量 第 1 行/).fill('6');
  await submitOperation(page, /新建到货通知：已完成/);
  await page.keyboard.press('Escape');
  await page.getByRole('tab', { name: /到货预约/ }).click();
  const search = page.getByPlaceholder(/通知号、入库单/);
  await search.fill(notice);
  await search.press('Enter');
  await openRow(page, notice);
  const drawer = page.locator('.ant-drawer-content').first();
  await expect(drawer.getByText('已预告')).toBeVisible();
  await expect(drawer.getByRole('button', { name: '登记实到' })).toHaveCount(0);
  await drawer.getByRole('button', { name: '调整计划' }).click();
  await searchPick(page, modal.locator('.ant-select-selector').first(), f.dock.code);
  await modal.getByLabel('预约结束时间').fill(then(26));
  await modal.getByLabel('变更原因').fill('已确认可用收货月台');
  await submitOperation(page, /调整到货计划：已完成/);
  await expect(drawer.getByText('已预约')).toBeVisible();
  expect(sql("select count(*) from receipt where warehouse_id=" + f.warehouseId)).toBe('0');
  await page.screenshot({ path: evidence + '/screenshots/reserved.png', fullPage: true });
  await drawer.getByRole('button', { name: '登记实到' }).click();
  await modal.getByLabel('实到收货单号').fill(receipt);
  await submitOperation(page, /预约车辆到达：已完成/);
  await drawer.getByRole('button', { name: '查看收货单 ' + receipt }).click();
  const delivery = page.locator('.ant-drawer-content').last();
  await expect(delivery.getByText(notice, { exact: true })).toBeVisible();
  expect(sql('select count(*) from stock_ledger where product_id=' + f.productId)).toBe('0');
  await delivery.getByRole('button', { name: '收货确认' }).click();
  const amount = modal.getByLabel('本次收货数量');
  await expect(amount).toHaveValue('6');
  await amount.fill('4');
  await submitOperation(page, /收货确认（第 1 行）：已完成/);
  await expect(delivery.getByRole('button', { name: '结束本批，继续到货' })).toBeVisible();
  await delivery.getByRole('button', { name: '收货确认' }).click();
  await expect(amount).toHaveValue('2');
  await page.keyboard.press('Escape');
  await expect(modal).toHaveCount(0);
  await page.screenshot({ path: evidence + '/screenshots/received.png', fullPage: true });
  expect(sql("select state || ':' || version from arrival_notice where notice_no='" + notice + "'")).toBe('arrived:3');
  expect(sql('select sum(on_hand)::int from stock_balance where product_id=' + f.productId)).toBe('4');
  expect(errors).toEqual([]);
});
