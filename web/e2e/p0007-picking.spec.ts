import { expect, test } from '@playwright/test';
import { buildWarehouse, business, expandRow, login, relogin, selectWarehouse,
  sql, stockOnShelf, submitOperation, token } from './support/console';

const evidence = process.env.FFWMS_EVIDENCE
  ? `../docs/evidence/${process.env.FFWMS_EVIDENCE}` : '../docs/evidence/p0007/picking';

test('多行拣货先确认第二行，部分过账后继续首行，保留短拣说明', async ({ page }) => {
  test.setTimeout(150_000);
  const errors: string[] = [];
  page.on('response', r => { if (r.status() >= 500) errors.push(new URL(r.url()).pathname); });
  await login(page);
  const suffix = Date.now().toString(36).slice(-6).toUpperCase();
  const auth = await token(page);
  const f = await buildWarehouse(page, auth, suffix);
  await stockOnShelf(page, auth, f, '7', 'MULTI');
  await relogin(page);
  const account = await token(page);
  const call = (key: string, payload: Record<string, unknown>) => business(page, account, key, payload);
  const { order_id } = await call('CAP-OUT-001', {
    order_no: 'MULTI' + suffix, warehouse_id: f.warehouseId, owner_id: f.ownerId, staging_location_id: f.staging.id,
    lines: ['4', '3'].map(qty => ({ product_id: f.productId, qty })),
  });
  await call('CAP-OUT-002', { order_id });
  await call('CAP-OUT-003', { order_id });
  const { task_id, task_no } = await call('CAP-WEB-014', { order_id, staging_location_id: f.staging.id });
  await call('CAP-TASK-008', { task_id, assignee: 'picker' });
  await page.goto('/app/tasks');
  await selectWarehouse(page, f.warehouseCode);
  const task = new RegExp(String(task_no));
  await expandRow(page, task);
  await page.getByRole('button', { name: '拣货确认' }).click();
  const modal = page.locator('.ant-modal-content');
  await modal.locator('.ant-select-selector').first().click();
  await page.locator('.ant-select-dropdown:visible').getByText(/第 2 行/).click();
  await expect(modal.getByPlaceholder('实拣数量')).toHaveValue(/^3(\.0+)?$/);
  await modal.getByPlaceholder('实拣数量').fill('2');
  await modal.locator('.ant-select-selector').last().click();
  await page.locator('.ant-select-dropdown:visible').getByText('发现损坏', { exact: true }).click();
  await modal.getByLabel('现场说明（可选）').fill('余一件外观异常，已报告');
  await submitOperation(page, /拣货确认 .*：已完成/);
  await expandRow(page, task);
  await page.getByRole('button', { name: '拣货过账' }).click();
  await submitOperation(page, /拣货过账 .*：已完成/);
  await expandRow(page, task);
  await expect(page.getByRole('row', { name: task }).first()).toContainText('部分过账');
  await expect(page.getByRole('button', { name: '拣货过账' })).toHaveCount(0);
  await page.getByRole('button', { name: '拣货确认' }).click();
  await expect(modal.getByPlaceholder('实拣数量')).toHaveValue(/^4(\.0+)?$/);
  await submitOperation(page, /拣货确认 .*：已完成/);
  await expandRow(page, task);
  await page.getByRole('button', { name: '拣货过账' }).click();
  await submitOperation(page, /拣货过账 .*：已完成/);
  await page.getByRole('button', { name: '仅未完成' }).click();
  await expandRow(page, task);
  await expect(page.getByText('余一件外观异常，已报告')).toBeVisible();
  await expect(page.getByRole('button', { name: '拣货确认' })).toHaveCount(0);
  expect(sql(`select t.state,l.line_no,l.qty,l.posted_qty,e.actor,e.short_reason from task_line l
    join warehouse_task t on t.id=l.task_id join task_execution e on e.task_line_id=l.id
    where t.id=${task_id} and e.kind='confirm' order by l.line_no`))
    .toBe('posted|1|4.0000|4.0000|admin|\nposted|2|3.0000|2.0000|admin|damage');
  expect(sql(`select sum(on_hand),sum(reserved) from stock_balance where product_id=${f.productId}`))
    .toBe('7.0000|7.0000');
  expect(sql(`select on_hand,reserved from stock_balance where product_id=${f.productId}
    and location_id=${f.staging.id}`)).toBe('6.0000|6.0000');
  await expect(page.locator('.ant-message-notice')).toHaveCount(0);
  await page.screenshot({ path: `${evidence}/screenshots/multi.png`, fullPage: true, animations: 'disabled' });
  expect(errors).toEqual([]);
});
