/**
 * Scenario E — outbound exceptions (P0006.3 §7, §18-E).
 *
 * The point of the scenario is what happens when the warehouse *cannot* fulfil the order: partial
 * allocation, short picking, partial shipping, cancellation and reservation release must each be a
 * real business fact, and none of them may silently move stock that was never picked.
 */
import { expect, test } from '@playwright/test';
import {
  api, buildWarehouse, expandRow, login, openRow, relogin, searchPick,
  selectWarehouse, sql, stockOnShelf, submitOperation, token,
} from './support/console';

const EVIDENCE = process.env.FFWMS_EVIDENCE
  ? `../docs/evidence/${process.env.FFWMS_EVIDENCE}` : '../docs/evidence/p0006.3';

test('E. 出库异常：部分分配、短拣、部分发运与取消释放', async ({ page }) => {
  test.setTimeout(300_000);
  await login(page);
  let auth = await token(page);
  const suffix = Date.now().toString(36).slice(-5).toUpperCase();
  const fixture = await buildWarehouse(page, auth, suffix);
  // only 5 on the shelf, for a demand of 10
  await stockOnShelf(page, auth, fixture, '5', 'E');

  await relogin(page);
  auth = await token(page);
  await page.goto('/app/outbound');
  await selectWarehouse(page, fixture.warehouseCode);

  const drawer = page.locator('.ant-drawer-content');

  // --- order A: cancel after reservation, which must release the claim again
  await page.goto('/app/outbound');
  await selectWarehouse(page, fixture.warehouseCode);
  await page.getByRole('button', { name: '新建出库单' }).click();
  const create2 = page.locator('.ant-modal-content');
  await create2.getByLabel('出库单号').fill(`C3EA${suffix}`);
  await searchPick(page, create2.locator('.ant-select-selector').first(), `C3OWN${suffix}`);
  await searchPick(page, create2.locator('.ant-select-selector').nth(2), fixture.sku);
  await create2.locator('input[placeholder="数量"]').fill('2');
  await submitOperation(page, /新建出库单：已完成/);
  await openRow(page, `C3EA${suffix}`);
  await drawer.getByRole('button', { name: '自动分配' }).click();
  await submitOperation(page, /分配 .*：已完成/);
  await drawer.getByRole('button', { name: '确认预占' }).click();
  await submitOperation(page, /预占 .*：已完成/);
  const reservedBefore = Number(sql(`select coalesce(sum(reserved),0) from stock_balance
    where product_id=${fixture.productId}`));
  expect(reservedBefore).toBeGreaterThan(0);

  await drawer.getByRole('button', { name: /取\s*消/ }).first().click();
  const cancel = page.locator('.ant-modal-content');
  await cancel.getByLabel('原因').fill('E2E 客户取消');
  await submitOperation(page, /取消 .*：已完成/);
  expect(sql(`select state from outbound_order where order_no='C3EA${suffix}'`)).toBe('cancelled');
  // the claim is released: the stock is allocatable again
  expect(Number(sql(`select coalesce(sum(reserved),0) from stock_balance
    where product_id=${fixture.productId}`))).toBe(0);
  await page.screenshot({ path: `${EVIDENCE}/screenshots/e2-cancelled.png`, fullPage: true });

  // Close the drawer the way the product does (mask click), so the toolbar is reachable again.
  await page.locator('.ant-drawer-mask').click({ position: { x: 5, y: 5 } }).catch(() => undefined);
  await expect(page.locator('.ant-drawer-open')).toHaveCount(0, { timeout: 15_000 });

  // --- order 1: demand 10, stock 5 → partial allocation, short pick, partial shipment
  await page.getByRole('button', { name: '新建出库单' }).click();
  const create = page.locator('.ant-modal-content');
  await create.getByLabel('出库单号').fill(`C3E10${suffix}`);
  await searchPick(page, create.locator('.ant-select-selector').first(), `C3OWN${suffix}`);
  await searchPick(page, create.locator('.ant-select-selector').nth(2), fixture.sku);
  await create.locator('input[placeholder="数量"]').fill('10');
  await expect(create.getByPlaceholder('基本单位')).toHaveValue('EA');
  await create.locator('.ant-form-item').filter({ hasText: '优先级' }).locator('.ant-select-selector').click();
  await page.locator('.ant-select-dropdown:visible').getByText('紧急', { exact: true }).click();
  const promise = create.getByPlaceholder('未约定');
  await promise.fill('2020-07-01 08:00:00');
  await promise.press('Enter');
  await expect(promise).toHaveValue('2020-07-01 08:00:00');
  await submitOperation(page, /新建出库单：已完成/);

  await openRow(page, `C3E10${suffix}`);
  await drawer.getByRole('button', { name: '自动分配' }).click();
  await submitOperation(page, /分配 .*：已完成/);

  // the shortfall is a recorded fact, not an error the screen hides
  const afterAllocate = sql(`select state, allocated_qty, short_qty from outbound_line
    where order_id=(select id from outbound_order where order_no='C3E10${suffix}')`);
  expect(afterAllocate).toContain('partially_allocated');
  expect(afterAllocate).toMatch(/5\.0000\|5\.0000/);

  await drawer.getByRole('button', { name: '确认预占' }).click();
  await submitOperation(page, /预占 .*：已完成/);
  // the reservation is the business fact: the stock is now claimed for this order
  expect(sql(`select total_qty from reservation_group order by id desc limit 1`)).toBe('5.0000');
  expect(Number(sql(`select coalesce(sum(reserved),0) from stock_balance
    where product_id=${fixture.productId}`))).toBe(5);

  await drawer.getByRole('button', { name: '创建拣货任务' }).click();
  await searchPick(page, page.locator('.ant-modal-content .ant-select-selector').first(),
    fixture.staging.code);
  await submitOperation(page, /创建拣货任务 .*：已完成/);
  await page.goto('/app/outbound');
  await selectWarehouse(page, fixture.warehouseCode);

  // short pick: confirm 3 of the 5 reserved units, then post
  await page.getByRole('menuitem', { name: '任务中心' }).click();
  await expandRow(page, /PICK-/);
  await page.getByRole('button', { name: /拣货确认/ }).first().click();
  const pick = page.locator('.ant-modal-content');
  await pick.locator('input[placeholder="实拣数量"]').fill('3');
  await pick.locator('.ant-select-selector').last().click();
  await page.locator('.ant-select-dropdown:visible').getByText('现场短少', { exact: true }).click();
  await pick.getByLabel('现场说明（可选）').fill('现场核实短少两件');
  await submitOperation(page, /拣货确认 .*：已完成/);
  await expandRow(page, /PICK-/);
  await expect(page.getByText('现场核实短少两件')).toBeVisible();
  expect(sql(`select e.actor,e.short_reason,e.qty from task_execution e join task_line l on e.task_line_id=l.id
    join warehouse_task t on t.id=l.task_id where t.warehouse_id=${fixture.warehouseId}
    and t.kind='pick' and e.kind='confirm'`)).toBe('admin|missing|3.0000');
  await page.getByRole('button', { name: '拣货过账' }).first().click();
  await submitOperation(page, /拣货过账 .*：已完成/);

  // A pick moves stock BIN → STAGE: the warehouse total is unchanged (5), and exactly the picked
  // 3 units now sit at the staging position.
  const afterPick = await api(page).call(auth, 'CAP-WEB-003', {
    warehouse_id: fixture.warehouseId, product_id: fixture.productId });
  const pickRows = (afterPick.body.result as {
    rows: { on_hand: string; location_id: number }[] }).rows;
  expect(pickRows.reduce((sum, row) => sum + Number(row.on_hand), 0)).toBe(5);
  const staged = pickRows.filter((row) => row.location_id === fixture.staging.id)
    .reduce((sum, row) => sum + Number(row.on_hand), 0);
  expect(staged).toBe(3);
  expect(sql(`select count(*) from staging_binding where outbound_line_id=(
    select id from outbound_line where order_id=(select id from outbound_order
      where order_no='C3E10${suffix}'))`)).toBe('1');

  // partial shipment of what was staged (navigating back unmounts the task centre's drawer state)
  await page.goto('/app/outbound');
  await selectWarehouse(page, fixture.warehouseCode);
  await openRow(page, `C3E10${suffix}`);
  await drawer.getByRole('button', { name: '创建发运单' }).click();
  const shipCreate = page.locator('.ant-modal-content');
  await shipCreate.getByLabel('发运单号').fill(`C3ESHP${suffix}`);
  await submitOperation(page, /从暂存创建发运单 .*：已完成/);
  await drawer.getByRole('button', { name: `发运 C3ESHP${suffix}` }).click();
  await submitOperation(page, /发运 .*：已完成/);

  const orderState = sql(`select state from outbound_order
    where order_no='C3E10${suffix}'`);
  expect(orderState).toBe('partially_shipped');
  await expect(drawer.getByRole('button', { name: '关闭单据' })).toHaveCount(0);
  await expect(drawer.getByRole('button', { name: '补充分配' })).toBeVisible();
  await expect(drawer.getByRole('button', { name: '继续拣货' })).toBeVisible();
  expect(sql(`select state from shipment where shipment_no='C3ESHP${suffix}'`)).toBe('shipped');
  // the remaining 2 units stay in stock: shipping is the only step that reduces it
  const afterShip = await api(page).call(auth, 'CAP-WEB-003', {
    warehouse_id: fixture.warehouseId, product_id: fixture.productId });
  const rest = (afterShip.body.result as { rows: { on_hand: string }[] }).rows;
  expect(rest.reduce((sum, row) => sum + Number(row.on_hand), 0)).toBe(2);
  await page.screenshot({ path: `${EVIDENCE}/screenshots/e1-partial-shipment.png`,
    fullPage: true, animations: 'disabled' });
  await drawer.getByRole('button', { name: '继续拣货' }).click();
  await submitOperation(page, /创建拣货任务 .*：已完成/);
  await expect(drawer.getByRole('button', { name: '继续拣货' })).toHaveCount(0);
  const followUp = sql(`select t.task_no, l.qty from warehouse_task t join task_line l on l.task_id=t.id
    join outbound_allocation a on a.id=l.outbound_allocation_id
    join outbound_line ol on ol.id=a.order_line_id join outbound_order o on o.id=ol.order_id
    where o.order_no='C3E10${suffix}' and t.state='created'`);
  expect(followUp.split('|').slice(1)).toEqual(['2.0000']);
  await drawer.locator('.ant-drawer-close').click();
  await expect(page.locator('.ant-drawer-open')).toHaveCount(0);
  await page.getByRole('menuitem', { name: '任务中心' }).click();
  const taskNo = followUp.split('|')[0];
  await expandRow(page, new RegExp(taskNo));
  await page.getByRole('button', { name: /拣货确认/ }).first().click();
  await pick.locator('input[placeholder="实拣数量"]').fill('2');
  await submitOperation(page, /拣货确认 .*：已完成/);
  await expandRow(page, new RegExp(taskNo));
  await page.getByRole('button', { name: '拣货过账' }).first().click();
  await submitOperation(page, /拣货过账 .*：已完成/);
  expect(sql(`select o.state, l.picked_qty, l.shipped_qty, l.short_qty from outbound_order o
    join outbound_line l on l.order_id=o.id where o.order_no='C3E10${suffix}'`))
    .toBe('partially_shipped|5.0000|3.0000|5.0000');
  expect(sql(`select sum(reserved) from stock_balance where product_id=${fixture.productId}`)).toBe('2.0000');
  await page.goto('/app/outbound');
  await selectWarehouse(page, fixture.warehouseCode);
  await page.setViewportSize({ width: 1800, height: 960 });
  await page.getByRole('tab', { name: '履约与积压' }).click();
  const panel = page.getByRole('tabpanel', { name: '履约与积压' });
  await panel.getByPlaceholder('单号 / 客户参考 / 物料').fill(`C3E10${suffix}`);
  await panel.getByRole('button', { name: '查询履约' }).click();
  const entry = panel.getByRole('row').filter({ hasText: `C3E10${suffix}` });
  await expect(entry).toContainText('紧急');
  await expect(entry).toContainText('逾期');
  await expect(entry.locator('td').last()).toHaveText('0');
  const cells = (await entry.locator('td').allTextContents()).slice(-9);
  expect(cells).toEqual(['10', '3', '7', '5', '0', '2', '0', '2', '0']);
  await entry.locator('.ant-table-row-expand-icon').click();
  for (const [label, note] of [['运输延误', '已联系承运人改约'], ['已解除', '承运人已确认新时间']]) {
    await panel.getByRole('button', { name: '登记跟进' }).click();
    const modal = page.locator('.ant-modal-content');
    await modal.locator('.ant-select-selector').click();
    await page.locator('.ant-select-dropdown:visible').getByText(label, { exact: true }).click();
    await modal.locator('textarea').fill(note);
    await submitOperation(page, /跟进出库单 .*：已完成/);
    await expect(panel.getByText(note, { exact: false }).first()).toBeVisible();
    if (label === '运输延误') {
      await expect(entry).toContainText(label);
      await expect(page.locator('.ant-message-notice')).toHaveCount(0);
      await page.screenshot({ path: `${EVIDENCE}/screenshots/e3-fulfilment.png`, fullPage: true, animations: 'disabled' });
    }
  }
  await expect(entry).not.toContainText('运输延误');
  await entry.getByRole('button', { name: `C3E10${suffix}` }).click();
  await expect(drawer).toContainText('紧急');
  await expect(drawer.getByRole('button', { name: '补充分配' })).toBeVisible();
  expect(sql(`select string_agg(n.reason, ',' order by n.revision) from fulfilment_note n
    join outbound_order o on n.order_id=o.id where o.order_no='C3E10${suffix}'`)).toBe('transport,resolved');
  expect(sql(`select sum(reserved) from stock_balance where product_id=${fixture.productId}`)).toBe('2.0000');
});
