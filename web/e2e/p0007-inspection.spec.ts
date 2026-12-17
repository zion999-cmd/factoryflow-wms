import { expect, test } from '@playwright/test';
import { ADMIN, buildWarehouse, business, login, relogin, selectWarehouse,
  sql, submitOperation, token } from './support/console';

const evidence = process.env.FFWMS_EVIDENCE
  ? '../docs/evidence/' + process.env.FFWMS_EVIDENCE : '../docs/evidence/p0007/inspection';

test('比例抽检放行，余量全检后不合格隔离', async ({ page }) => {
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
  const modal = page.locator('.ant-modal-content');
  const choose = async (label: string, text: string) => {
    await modal.locator('.ant-form-item').filter({ hasText: label }).locator('.ant-select').click();
    await page.locator('.ant-select-dropdown:visible .ant-select-item-option').filter({ hasText: text }).click();
  };
  for (const pass of [true, false]) {
    const waiting = page.getByRole('row').filter({ hasText: f.sku }).filter({ has: page.getByRole('radio') })
      .filter({ hasText: '待检' });
    await waiting.getByRole('radio').check();
    await page.getByRole('button', { name: '登记抽检或全检' }).click();
    await modal.getByLabel('本次受检量').fill(pass ? '4' : '2');
    if (pass) await modal.getByLabel('取样比例').fill('30');
    else await choose('取样方式', '全检');
    await modal.getByLabel('实检量').fill('2');
    await modal.getByLabel('不合格量').fill(pass ? '0' : '1');
    const report = (pass ? 'QC-A' : 'QC-B') + suffix;
    await modal.getByLabel('检验凭据').fill(report);
    await modal.getByLabel('检验说明').fill(pass ? '外观正常' : '一件破损');
    await choose('处置结论', pass ? '合格放行' : '不合格隔离');
    await submitOperation(page, /登记检验 .*：已完成/);
    const history = page.getByRole('row').filter({ hasText: report });
    await expect(history).toContainText(ADMIN);
    await expect(history).toContainText(pass ? '比例抽检 30% · 应检 2 · 实检 2 · 不合格 0' : '全检 · 应检 2 · 实检 2 · 不合格 1');
    await expect(history).toContainText(pass ? '可用' : '隔离');
  }
  const actual = (state: string) => Number(sql('select coalesce(sum(s.on_hand),0) from stock_balance s '
    + 'join inventory_identity i on s.identity_id=i.id where s.location_id=' + f.dock.id
    + ' and s.product_id=' + f.productId + " and i.quality_status='" + state + "'"));
  expect(['AVAILABLE', 'BLOCKED', 'QUARANTINE'].map(actual)).toEqual([4, 2, 0]);
  await page.screenshot({ animations: 'disabled', path: evidence + '/screenshots/inspection.png', fullPage: true });
  expect(errors).toEqual([]);
});
