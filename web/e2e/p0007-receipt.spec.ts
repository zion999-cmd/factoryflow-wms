import { openStation } from './support/console';
import { expect, test } from '@playwright/test';
import { ADMIN, APPROVER, buildWarehouse, business, login, openRow, relogin, selectWarehouse,
  sql, submitOperation, token } from './support/console';

const evidence = process.env.FFWMS_EVIDENCE
  ? `../docs/evidence/${process.env.FFWMS_EVIDENCE}` : '../docs/evidence/p0007/receipt';

test('首批留单，次批按累计余量收货，独立审批后重新进入原单办理短收', async ({ page, browser }) => {
  test.setTimeout(150_000);
  const errors: string[] = [];
  page.on('response', response => {
    if (response.status() >= 500) errors.push(new URL(response.url()).pathname);
  });
  await login(page);
  const suffix = Date.now().toString(36).slice(-6).toUpperCase();
  const f = await buildWarehouse(page, await token(page), suffix);
  await relogin(page);
  const auth = await token(page);
  const orderNo = 'SUP' + suffix;
  const order = await business(page, auth, 'CAP-IN-006', {
    order_no: orderNo, warehouse_id: f.warehouseId, owner_id: f.ownerId, dispatch: true,
    lines: [{ product_id: f.productId, expected_qty: '10', uom: 'EA' }],
  });
  const register = (receipt_no: string) => business(page, auth, 'CAP-IN-007', {
    receipt_no, inbound_order_id: order.inbound_order_id, dock_location_id: f.dock.id,
  });
  const drawer = page.locator('.ant-drawer-content');
  async function openReceipt(name: string) {
    await openStation(page, 'inbound');
    await selectWarehouse(page, f.warehouseCode);
    if (process.env.FFWMS_FIELD_TEST==='1') {
      const scan=page.getByLabel('扫描入库单号');
      await scan.fill(name);
      await scan.press('Enter');
      await expect(page.getByText('清除扫码条件 · '+name)).toBeVisible();
    }
    await page.getByRole('tab', { name: /收货单/ }).click();
    await openRow(page, name);
    await expect(drawer.getByText(orderNo, { exact: true })).toBeVisible();
  }
  async function receive(suggested: string, actual: string) {
    await drawer.getByRole('button', { name: '收货确认' }).click();
    const qty = page.locator('.ant-modal-content').getByLabel('本次收货数量');
    await expect(qty).toHaveValue(suggested);
    await qty.fill(actual);
    await submitOperation(page, /收货确认（第 1 行）：已完成/);
  }
  await register('FIRST' + suffix);
  await openReceipt('FIRST' + suffix);
  await receive('10', '4');
  await drawer.getByRole('button', { name: '结束本批，继续到货' }).click();
  await submitOperation(page, /结束本批收货：已完成/);
  expect(sql(`select state from inbound_order where order_no='${orderNo}'`)).toBe('partially_received');
  const second = await register('NEXT' + suffix);
  await openReceipt('NEXT' + suffix);
  await receive('6', '3');
  await drawer.getByRole('button', { name: '核对短收及申请' }).click();
  await drawer.getByLabel('短收原因').fill('供应商确认余下三件不再到货');
  await drawer.getByRole('button', { name: '确认剩余不再到货' }).click();
  await drawer.getByRole('button', { name: '申请短收审批' }).click();
  await expect(drawer.getByText('待独立审批', { exact: true })).toBeVisible();
  await page.reload();
  const independent = await browser.newContext();
  try {
    const review = await independent.newPage();
    await login(review, APPROVER);
    await review.getByRole('menuitem', { name: '审批中心' }).click();
    await review.getByRole('row').filter({ hasText: '入库短收' }).getByRole('button').click();
    const basis = review.locator('.ant-drawer-content');
    await expect(basis.getByText(/供应商确认余下三件/)).toBeVisible();
    await expect(basis.getByText(f.sku)).toBeVisible();
    await expect(basis.getByText(/NEXT/)).toBeVisible();
    await review.screenshot({ path: `${evidence}/screenshots/short-review.png`, fullPage: true });
    await basis.getByPlaceholder('审批意见（可选）').fill('已核实七件实收及三件差额');
    await basis.getByRole('button', { name: /批\s*准/ }).click();
    await expect.poll(() => sql("select status from approval_request where capability_id='CAP-IN-012'")).toBe('approved');
  } finally {
    await independent.close();
  }
  expect(sql(`select state from receipt where id=${second.receipt_id}`)).toBe('receiving');
  await openReceipt('NEXT' + suffix);
  await drawer.getByRole('button', { name: '核对短收及申请' }).click();
  await drawer.getByRole('button', { name: '执行短收并关闭' }).click();
  await expect.poll(() => sql(`select state from inbound_order where order_no='${orderNo}'`)).toBe('closed');
  await expect(drawer.getByRole('button', { name: '收货确认' })).toHaveCount(0);
  await expect(drawer.getByText('短收', { exact: true })).toBeVisible();
  expect(sql(`select qty::int from receipt_variance where receipt_id=${second.receipt_id}
    and kind='short_receipt' and state='closed' and decided_by='${APPROVER}'`)).toBe('3');
  expect(sql(`select sum(on_hand)::int from stock_balance where product_id=${f.productId}`)).toBe('7');
  expect(sql(`select count(*) from stock_ledger where product_id=${f.productId} and actor='${ADMIN}'`)).toBe('2');
  expect(sql("select status from approval_request where capability_id='CAP-IN-012'")).toBe('consumed');
  expect(errors).toEqual([]);
  await page.screenshot({ path: `${evidence}/screenshots/short-settled.png`, fullPage: true });
});
