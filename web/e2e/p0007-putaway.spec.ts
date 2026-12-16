import { expect, test } from '@playwright/test';
import { ADMIN, buildWarehouse, business, expandRow, login, relogin, searchPick, selectWarehouse,
  sql, submitOperation, token } from './support/console';

const evidence = process.env.FFWMS_EVIDENCE
  ? '../docs/evidence/' + process.env.FFWMS_EVIDENCE : '../docs/evidence/p0007/putaway';

test('部分放行后按质量逐行上架，实作不足的余额二次入位', async ({ page }) => {
  test.setTimeout(180_000);
  const errors: string[] = [];
  page.on('response', response => {
    if (response.status() >= 500) errors.push(new URL(response.url()).pathname);
  });
  await login(page);
  const suffix = Date.now().toString(36).slice(-6).toUpperCase();
  const f = await buildWarehouse(page, await token(page), suffix);
  await relogin(page);
  const auth = await token(page);
  const order = await business(page, auth, 'CAP-IN-006', {
    order_no: 'PA' + suffix, warehouse_id: f.warehouseId, owner_id: f.ownerId, dispatch: true,
    lines: [{ product_id: f.productId, expected_qty: '6', uom: 'EA' }],
  });
  const receiptNo = 'ARR' + suffix;
  const receipt = await business(page, auth, 'CAP-IN-007', {
    receipt_no: receiptNo, inbound_order_id: order.inbound_order_id, dock_location_id: f.dock.id,
  });
  await business(page, auth, 'CAP-IN-008', {
    receipt_id: receipt.receipt_id, line_no: 1, qty: '6', quality_status: 'QUARANTINE',
  });
  await page.goto('/app/inbound/inspection');
  await selectWarehouse(page, f.warehouseCode);
  await page.getByRole('row').filter({ hasText: f.sku }).getByRole('radio').check();
  await page.getByRole('button', { name: '放行（可指定数量）' }).click();
  const modal = page.locator('.ant-modal-content');
  await modal.locator('input').first().fill('4');
  await modal.getByLabel('质检结论').fill('逐件外观复验合格');
  await submitOperation(page, /部分放行 .*：已完成/);
  const history = page.getByRole('row').filter({ hasText: '逐件外观复验合格' });
  await expect(history).toContainText(ADMIN);
  await expect(history).toContainText(f.sku);
  await expect(history).toContainText('可用');
  await page.getByRole('menuitem', { name: '上架作业' }).click();
  const search = page.getByPlaceholder('收货单、物料、容器、批次或序列号');
  await search.fill(receiptNo);
  await search.press('Enter');
  const choices = page.getByRole('row').filter({ hasText: f.dock.code }).filter({ has: page.getByRole('checkbox') });
  await expect(choices).toHaveCount(2);
  await choices.filter({ hasText: '可用' }).getByRole('checkbox').check();
  await expect(page.getByText(/建议库位.*现场仍需核对/)).toBeVisible();
  await choices.filter({ hasText: '待检' }).getByRole('checkbox').check();
  async function create() {
    await page.getByRole('button', { name: '创建上架任务' }).click();
    await submitOperation(page, /从需求创建上架任务：已完成/);
    await expandRow(page, /PUT-/);
  }
  async function confirm(name: string, qty: string) {
    await page.getByRole('button', { name, exact: true }).click();
    await modal.getByLabel('实做数量').fill(qty);
    await searchPick(page, modal.locator('.ant-select-selector').first(), f.rack.code);
    await modal.getByLabel('执行证据（可选）').fill('现场核对' + qty + '件');
    await submitOperation(page, /确认任务行 .*：已完成/);
  }
  async function post() {
    await page.getByRole('button', { name: /^过\s*账$/ }).click();
    await submitOperation(page, /过账任务 .*：已完成/);
  }
  const balance = (location: number) => sql('select coalesce(sum(on_hand),0)::int from stock_balance where product_id='
    + f.productId + ' and location_id=' + location);
  await create();
  await confirm('确认第 2 行', '2');
  await confirm('确认第 1 行', '3');
  expect(balance(f.dock.id)).toBe('6');
  await post();
  await expect(choices).toHaveCount(1);
  await expect(choices).toContainText('可用');
  expect(balance(f.dock.id)).toBe('1');
  expect(balance(f.rack.id)).toBe('5');
  await page.screenshot({ path: evidence + '/screenshots/partial.png', fullPage: true });
  await choices.getByRole('checkbox').check();
  await create();
  await confirm('确认执行', '1');
  await post();
  await expect(choices).toHaveCount(0);
  expect(balance(f.dock.id)).toBe('0');
  expect(balance(f.rack.id)).toBe('6');
  expect(sql("select count(*) from task_evidence where kind='manual' and actor='" + ADMIN + "'")).toBe('3');
  expect(sql("select count(*) from stock_ledger where movement_type='putaway' and product_id=" + f.productId)).toBe('6');
  expect(sql("select count(*) from putaway_demand where state='done' and receipt_id=" + receipt.receipt_id)).toBe('3');
  expect(errors).toEqual([]);
  await page.screenshot({ path: evidence + '/screenshots/settled.png', fullPage: true });
});
