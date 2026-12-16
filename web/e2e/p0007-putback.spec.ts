import { expect, test } from '@playwright/test';
import { api, buildWarehouse, business, login, openRow, relogin, selectWarehouse,
  sql, stockOnShelf, submitOperation, token } from './support/console';

const evidence = process.env.FFWMS_EVIDENCE
  ? `../docs/evidence/${process.env.FFWMS_EVIDENCE}` : '../docs/evidence/p0007/putback';

test('已拣五件实发三件后两件退拣回原货位，独立终止余量', async ({ page }) => {
  test.setTimeout(150_000);
  const failures: string[] = [];
  page.on('response', response => {
    if (response.status() >= 500) failures.push(new URL(response.url()).pathname);
  });
  await login(page);
  const suffix = Date.now().toString(36).slice(-6).toUpperCase();
  const name = 'BACK' + suffix;
  const auth = await token(page);
  const f = await buildWarehouse(page, auth, suffix);
  await stockOnShelf(page, auth, f, '5', 'BACK');
  await relogin(page);
  const account = await token(page);
  const call = (key: string, payload: Record<string, unknown>) => business(page, account, key, payload);
  const { order_id } = await call('CAP-OUT-001', {
    order_no: name, warehouse_id: f.warehouseId, owner_id: f.ownerId, staging_location_id: f.staging.id,
    lines: [{ product_id: f.productId, qty: '10' }],
  });
  await call('CAP-OUT-002', { order_id });
  await call('CAP-OUT-003', { order_id });
  const { task_id } = await call('CAP-WEB-014', { order_id, staging_location_id: f.staging.id });
  await call('CAP-TASK-008', { task_id, assignee: 'picker' });
  await call('CAP-OUT-004', { task_id, line_no: 1, qty: '5' });
  await call('CAP-OUT-004', { task_id });
  const original = await api(page).call(account, 'CAP-WEB-002', { order_id });
  expect(original.status).toBe(200);
  const doc = original.body.result as Record<string, unknown>;
  const binding = (doc.rows as { lines: { staged: { id: number }[] }[] }[])[0]!.lines[0]!.staged[0]!.id;
  const { shipment_id } = await call('CAP-WEB-010', {
    order_id, shipment_no: 'DISPATCH' + suffix, lines: [{ binding_id: binding, qty: '3' }],
  });
  await call('CAP-OUT-005', { shipment_id });
  const stock = () => sql(`select sum(on_hand),sum(reserved) from stock_balance where product_id=${f.productId}`);
  expect(stock()).toBe('2.0000|2.0000');
  const ledger = sql('select count(*) from stock_ledger');
  await page.goto('/app/outbound');
  await selectWarehouse(page, f.warehouseCode);
  await openRow(page, name);
  const drawer = page.locator('.ant-drawer-content');
  await expect(drawer.getByRole('button', { name: '终止未发余量' })).toHaveCount(0);
  await drawer.getByRole('button', { name: '退拣回原位' }).click();
  await expect(drawer.getByRole('columnheader', { name: '原货位', exact: true })).toBeVisible();
  await drawer.getByRole('button', { name: '确认实际退回' }).click();
  const modal = page.locator('.ant-modal-content');
  await expect(modal.getByLabel('第 1 项退回实数')).toHaveValue('');
  await modal.getByLabel('第 1 项原货位').fill(f.rack.code);
  await modal.getByLabel('第 1 项退回实数').fill('2');
  await modal.getByLabel('退拣依据').fill('分车到货，余两件退回原位');
  await submitOperation(page, /退拣回原位 .*：已完成/);
  await expect(drawer.getByRole('button', { name: '终止未发余量' })).toBeVisible();
  expect(stock()).toBe('2.0000|2.0000');
  expect(sql(`select on_hand,reserved from stock_balance where product_id=${f.productId}
    and location_id=${f.rack.id}`)).toBe('2.0000|2.0000');
  expect(sql(`select on_hand,reserved from stock_balance where product_id=${f.productId}
    and location_id=${f.staging.id}`)).toBe('0.0000|0.0000');
  expect(sql(`select l.picked_qty,l.shipped_qty,t.posted_qty from outbound_line l
    join outbound_allocation a on a.order_line_id=l.id join task_line t on t.outbound_allocation_id=a.id
    where l.order_id=${order_id}`)).toBe('3.0000|3.0000|5.0000');
  expect(Number(sql('select count(*) from stock_ledger'))).toBe(Number(ledger) + 2);
  await drawer.getByText(/退拣回原位 · /).click();
  await expect(drawer.getByText('分车到货，余两件退回原位')).toBeVisible();
  await expect(page.locator('.ant-message-notice')).toHaveCount(0);
  await page.screenshot({ path: evidence + '/screenshots/putback.png', fullPage: true, animations: 'disabled' });
  await drawer.getByRole('button', { name: '终止未发余量' }).click();
  await drawer.getByRole('button', { name: '确认处置' }).click();
  await modal.getByLabel('处置依据').fill('客户后续通知取消剩余七件');
  await submitOperation(page, /终止未发余量 .*：已完成/);
  expect(stock()).toBe('2.0000|0.0000');
  expect(Number(sql('select count(*) from stock_ledger'))).toBe(Number(ledger) + 2);
  expect(sql(`select o.state,l.qty,l.shipped_qty,l.waived_qty from outbound_line l
    join outbound_order o on o.id=l.order_id where o.order_no='${name}'`)).toBe('closed|10.0000|3.0000|7.0000');
  expect(failures).toEqual([]);
});
