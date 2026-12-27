import { openStation } from './support/console';
import { role, staff } from './support/staff';
import { expect, test } from '@playwright/test';
import { api, buildWarehouse, business, login, openRow, relogin, selectWarehouse,
  sql, stockOnShelf, pickLocation, switchUser, submitOperation, token } from './support/console';

const evidence = process.env.FFWMS_EVIDENCE
  ? `../docs/evidence/${process.env.FFWMS_EVIDENCE}` : '../docs/evidence/p0007/reverse';

test('客户分批退货与独立质检、供应商批准拣货发运和关闭', async ({ page, browser }) => {
  test.setTimeout(210_000);
  const failures: string[] = [];
  page.on('response', response => {
    if (response.status() >= 500) failures.push(new URL(response.url()).pathname);
  });
  await login(page);
  const suffix = Date.now().toString(36).slice(-6).toUpperCase();
  const name = 'STOP' + suffix;
  const auth = await token(page);
  const f = await buildWarehouse(page, auth, suffix);
  await stockOnShelf(page, auth, f, '10', 'STOP');
  await relogin(page);
  const account = await token(page);
  const call = (key: string, payload: Record<string, unknown>) => business(page, account, key, payload);
  const { order_id } = await call('CAP-OUT-001', {
    order_no: name, warehouse_id: f.warehouseId, owner_id: f.ownerId, staging_location_id: f.staging.id,
    lines: [{ product_id: f.productId, qty: '3' }],
  });
  await call('CAP-OUT-002', { order_id });
  await call('CAP-OUT-003', { order_id });
  const { task_id } = await call('CAP-WEB-014', { order_id, staging_location_id: f.staging.id });
  await call('CAP-TASK-008', { task_id, assignee: 'picker' });
  await call('CAP-OUT-004', { task_id, line_no: 1, qty: '3' });
  await call('CAP-OUT-004', { task_id });
  const original = await api(page).call(account, 'CAP-WEB-002', { order_id });
  expect(original.status).toBe(200);
  const doc = original.body.result as Record<string, unknown>;
  const binding = (doc.rows as { lines: { staged: { id: number }[] }[] }[])[0]!.lines[0]!.staged[0]!.id;
  const { shipment_id } = await call('CAP-WEB-010', {
    order_id, shipment_no: 'DISPATCH' + suffix, lines: [{ binding_id: binding, qty: '3' }],
  });
  await call('CAP-OUT-005', { shipment_id });
  const rma = 'RT' + suffix;
  const vendor = 'SUP' + suffix;
  const scopes = { warehouses: [f.warehouseId], owners: [f.ownerId] };
  for (const [code, perms] of [
    ['seller', ['return.read','return.write','return.receive','stock.read','masterdata.read']],
    ['quality', ['return.read','return.quality']], ['buyer', ['return.read','return.supplier','stock.read']],
  ] as const) {
    await role(page, account, code + suffix, code + suffix, [...perms]);
    await staff(page, account, code + suffix, code + suffix, scopes);
  }
  async function visit(code: string) {
    await switchUser(page, code + suffix);
    await openStation(page, 'reverse');
    await selectWarehouse(page, f.warehouseCode);
  }
  const modal = page.locator('.ant-modal-content:visible').last();
  const drawer = page.locator('.ant-drawer-content:visible').last();
  async function action(text: string, qty?: string) {
    await drawer.getByRole('button', { name: text === '预占' ? /^预[ ]*占$/ : text, exact: true }).first().click();
    await modal.getByLabel('处理依据或交接凭证').fill(text + suffix);
    if (qty) await modal.getByLabel('实际数量').fill(qty);
    await submitOperation(page, new RegExp(text + '：已完成'));
  }
  await visit('seller');
  await page.getByRole('button', { name: '新建退货单' }).click();
  await page.getByRole('button', { name: '申请退货', exact: true }).click();
  await modal.getByLabel('退货单号').fill(rma);
  await modal.getByLabel('退货原因').fill('客户余量退回');
  await modal.getByLabel('申请数量').fill('3');
  await submitOperation(page, /申请客户退货：已完成/);
  await openRow(page, rma);
  for (const qty of ['1','2']) {
    await drawer.getByRole('button', { name: '退货收货' }).click();
    await modal.getByLabel('收货单号').fill(rma + qty);
    await pickLocation(page, modal, f.dock.code);
    await modal.getByLabel('实际数量').fill(qty);
    await submitOperation(page, /退货隔离收货：已完成/);
    await expect(drawer.getByText(rma + qty, { exact: false }).first()).toBeVisible();
  }
  const quality = (state: string) => sql(`select coalesce(sum(b.on_hand),0) from stock_balance b join
    inventory_identity i on i.id=b.identity_id where b.location_id=${f.dock.id} and i.quality_status='${state}'`);
  expect(Number(quality('QUARANTINE'))).toBe(3);
  await visit('quality');
  await openRow(page, rma);
  for (let i=0; i<2; i++) {
    await action('检验合格');
    await action('恢复可用');
  }
  expect(Number(quality('AVAILABLE'))).toBe(3);
  await visit('seller');
  await openRow(page, rma);
  await action('确认关闭');
  await expect(drawer.getByText('已关闭').first()).toBeVisible();
  await page.screenshot({ path: evidence + '/customer.png', animations: 'disabled' });
  await visit('buyer');
  await page.getByRole('tab', { name: '供应商退货与报废' }).click();
  await page.getByRole('button', { name: '供应商退货', exact: true }).click();
  await page.getByRole('button', { name: '新建退货', exact: true }).click();
  await modal.getByRole('row').filter({ hasText: f.rack.code }).getByRole('button').click();
  await modal.getByPlaceholder('退供单号').fill(vendor);
  await modal.getByPlaceholder('原因（至少三字）').fill('来料规格不符');
  await modal.getByPlaceholder('退供数量').fill('2');
  await modal.getByRole('button', { name: '生成申请内容' }).click();
  await modal.getByRole('button', { name: '申请退货审批' }).click();
  await expect(modal.getByText('待独立审批').first()).toBeVisible();
  const other = await browser.newContext();
  const approver = await other.newPage();
  await login(approver, process.env.FFWMS_E2E_APPROVER ?? 'approver');
  await approver.getByRole('menuitem', { name: '审批中心' }).click();
  await approver.getByRole('button', { name: /^[0-9a-f]{8}…$/ }).first().click();
  await approver.getByRole('button', { name: /批\s*准/ }).click();
  await expect(approver.locator('.ant-drawer').getByText('可执行')).toBeVisible();
  await other.close();
  await modal.getByRole('button', { name: '批准后建立退供单' }).click({ timeout: 30000 });
  await openRow(page, vendor);
  await action('预占');
  await action('原位拣货', '2');
  const stock = () => sql(`select sum(on_hand),sum(reserved) from stock_balance where location_id=${f.rack.id}`);
  expect(stock()).toBe('7.0000|2.0000');
  await action('确认实际发运', '2');
  expect(stock()).toBe('5.0000|0.0000');
  await action('确认关闭');
  await expect(drawer.getByText('已关闭').first()).toBeVisible();
  await page.screenshot({ path: evidence + '/supplier.png', animations: 'disabled' });
  expect(failures).toEqual([]);
});
