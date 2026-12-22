/**
 * Scenario J — task exceptions and recovery (P0006.3 §11, §18-J).
 *
 * A task is not the stock. This scenario proves that pausing, marking an exception, taking over,
 * resuming and finally posting are five separate facts, that a stalled movement is *diagnosed*
 * rather than assumed lost, and that none of the exception states move stock by themselves.
 */
import { expect, test } from '@playwright/test';
import {
  buildWarehouse, expandRow, login, pickLocation, relogin, searchPick, selectWarehouse, sql,
  stockOnShelf, submitOperation, token, api, switchUser,
} from './support/console';

import { role, staff } from './support/staff';

const EVIDENCE = process.env.FFWMS_EVIDENCE
  ? `../docs/evidence/${process.env.FFWMS_EVIDENCE}` : '../docs/evidence/p0006.3';

test('J. 任务异常、人工接管、暂停恢复与停滞诊断', async ({ page }) => {
  test.setTimeout(300_000);
  await login(page);
  let auth = await token(page);
  const suffix = Date.now().toString(36).slice(-5).toUpperCase();
  const fixture = await buildWarehouse(page, auth, suffix);
  // 4 units on the shelf, and a movement task from the shelf to another shelf slot
  const operator = 'move' + suffix;
  const supervisor = 'lead' + suffix;
  await role(page, auth, operator, '移库执行' + suffix, ['task.read', 'task.execute', 'task.post',
    'stock.read', 'masterdata.read']);
  for (const code of [operator, supervisor]) {
    await staff(page, auth, code, operator, { warehouses: [fixture.warehouseId], owners: [fixture.ownerId] });
  }
  await stockOnShelf(page, auth, fixture, '4', 'J');

  const otherLocationCode = sql(`select code from location
    where warehouse_id=${fixture.warehouseId} and kind='shelf' and id<>${fixture.rack.id}
    order by id limit 1`);
  const otherLocation = Number(sql(`select id from location
    where warehouse_id=${fixture.warehouseId} and kind='shelf' and id<>${fixture.rack.id}
    order by id limit 1`));
  await relogin(page);
  auth = await token(page);
  await page.goto('/app/operations');
  await selectWarehouse(page, fixture.warehouseCode);

  // create the internal move through the UI
  await page.getByRole('button', { name: '创建移库单' }).click();
  const create = page.locator('.ant-modal-content');
  await create.getByLabel('单号').fill(`C3JM${suffix}`);
  await searchPick(page, create.locator('.ant-select-selector').first(), fixture.sku);
  await create.locator('input[placeholder="数量"]').fill('2');
  await pickLocation(page, create, otherLocationCode);
  await submitOperation(page, /创建移库 \/ 调拨单：已完成/);

  // create the movement task from the order, then open it in the task centre
  await page.getByRole('row', { name: new RegExp(`C3JM${suffix}`) }).first()
    .getByRole('button', { name: '展开行' }).click();
  await page.getByRole('button', { name: '创建移库任务' }).first().click();
  await submitOperation(page, /创建移库任务 .*：已完成/);

  // Starting a movement is offered on the movement screen (it is where the operator is standing);
  // everything after it happens in the task centre, on the same task.
  await page.getByRole('button', { name: /刷\s*新/ }).first().click();
  const taskNo = `MV-C3JM${suffix}`;
  const card = page.locator('.ant-card').filter({ has: page.getByText('移库任务', { exact: true }) }).last();
  await card.getByRole('row').filter({ hasText: taskNo }).getByRole('button', { name: '展开行' }).click();
  const stockBefore = (await api(page).call(auth, 'CAP-WEB-003', {
    warehouse_id: fixture.warehouseId, product_id: fixture.productId }))
    .body.result as { rows: { on_hand: string }[] };
  const totalBefore = stockBefore.rows.reduce((sum, row) => sum + Number(row.on_hand), 0);

  // 1) assign while the task is still `created` (a started task cannot be assigned), then start
  await page.getByRole('button', { name: /分\s*派/ }).first().click();
  await searchPick(page, page.locator('.ant-modal-content .ant-select-selector').first(), operator);
  await page.locator('.ant-modal-content').getByLabel('设备（可选）').fill('LIFT-' + suffix);
  await submitOperation(page, /分派任务 .*：已完成/);

  expect(sql(`select assigned_to||'/'||device from warehouse_task where task_no='${taskNo}'`))
    .toBe(operator + '/LIFT-' + suffix);
  await page.getByRole('button', { name: '开始位移' }).first().click();
  await submitOperation(page, /开始位移 .*：已完成/);
  expect(sql(`select state from warehouse_task where task_no='${taskNo}'`)).toBe('in_progress');

  await page.getByRole('menuitem', { name: '任务中心' }).click();
  await selectWarehouse(page, fixture.warehouseCode);
  await expandRow(page, new RegExp(taskNo));

  // in-transit protection exists and the stock is still on hand (nothing has been posted)
  expect(Number(sql(`select count(*) from task_transit where task_line_id in (
    select id from task_line where task_id=(select id from warehouse_task
      where task_no='${taskNo}'))`))).toBeGreaterThan(0);

  await expandRow(page, new RegExp(taskNo));
  await page.getByRole('button', { name: /暂\s*停/ }).first().click();
  await page.locator('.ant-modal-content').getByLabel('原因').fill('E2E 换人');
  await submitOperation(page, /暂停 .*：已完成/);
  expect(sql(`select state from warehouse_task where task_no='${taskNo}'`)).toBe('paused');

  await expandRow(page, new RegExp(taskNo));
  await page.getByRole('button', { name: /恢\s*复/ }).first().click();
  await submitOperation(page, /恢复 .*：已完成/);
  expect(sql(`select state from warehouse_task where task_no='${taskNo}'`)).toBe('in_progress');

  await expandRow(page, new RegExp(taskNo));
  await page.getByRole('button', { name: /异\s*常/ }).first().click();
  const exception = page.locator('.ant-modal-content');
  await exception.getByLabel('异常原因').fill('E2E 通道阻塞');
  await submitOperation(page, /登记异常 .*：已完成/);
  expect(sql(`select state from warehouse_task where task_no='${taskNo}'`)).toBe('exception');

  // a stalled task is diagnosed, not assumed lost
  await expandRow(page, new RegExp(taskNo));
  await page.getByRole('button', { name: '停滞诊断' }).first().click();
  await submitOperation(page, /停滞诊断 .*：已完成/);
  // diagnosis is read-only: the state and the stock are exactly what they were
  expect(sql(`select state from warehouse_task where task_no='${taskNo}'`)).toBe('exception');
  const afterDiagnosis = (await api(page).call(auth, 'CAP-WEB-003', {
    warehouse_id: fixture.warehouseId, product_id: fixture.productId }))
    .body.result as { rows: { on_hand: string }[] };
  expect(afterDiagnosis.rows.reduce((sum, row) => sum + Number(row.on_hand), 0)).toBe(totalBefore);

  // human takeover, then finish: confirm the line at the target, post it
  await expandRow(page, new RegExp(taskNo));
  await page.getByRole('button', { name: '人工接管' }).first().click();
  const takeover = page.locator('.ant-modal-content');
  await searchPick(page, takeover.locator('.ant-select-selector').first(), supervisor);
  await takeover.getByLabel('交接原因').fill('当班人员接回异常作业');
  await submitOperation(page, /人工接管 .*：已完成/);
  expect(sql(`select assigned_to from warehouse_task where task_no='${taskNo}'`)).toBe(supervisor);

  await switchUser(page, supervisor);
  auth = await token(page);
  await page.goto('/app/tasks');
  await selectWarehouse(page, fixture.warehouseCode);
  await expandRow(page, new RegExp(taskNo));
  await page.getByRole('button', { name: '确认执行' }).first().click();
  await searchPick(page, page.locator('.ant-modal-content .ant-select-selector').first(),
    sql(`select code from location where id=${otherLocation}`));
  await submitOperation(page, /确认任务行 .*：已完成/);
  await expandRow(page, new RegExp(taskNo));
  await page.getByRole('button', { name: /过\s*账/ }).first().click();
  await submitOperation(page, /过账任务 .*：已完成/);

  // the movement is conserving: total is unchanged, and the target location holds the 2 units
  expect(sql(`select state from warehouse_task where task_no='${taskNo}'`)).toBe('posted');
  expect(sql(`select distinct actor from task_execution where kind='confirm' and task_line_id in
    (select id from task_line where task_id=(select id from warehouse_task where task_no='${taskNo}'))`)).toBe(supervisor);
  const after = (await api(page).call(auth, 'CAP-WEB-003', {
    warehouse_id: fixture.warehouseId, product_id: fixture.productId }))
    .body.result as { rows: { on_hand: string; location_id: number }[] };
  expect(after.rows.reduce((sum, row) => sum + Number(row.on_hand), 0)).toBe(totalBefore);
  expect(after.rows.filter((row) => row.location_id === otherLocation)
    .reduce((sum, row) => sum + Number(row.on_hand), 0)).toBe(2);
  await page.screenshot({ path: `${EVIDENCE}/screenshots/j1-task-recovered.png`,
    fullPage: true });
});
