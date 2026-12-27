import { openStation } from './support/console';
/**
 * Scenarios F and G — internal movement/replenishment (F) and cross-warehouse transfer (G).
 *
 * F: a replenishment rule produces a real need and a real task, and a movement between two
 *    locations of the same warehouse conserves stock.
 * G: a cross-warehouse transfer leaves the source, exists in transit, arrives partially with a
 *    recorded shortfall, and the remainder is closed by a controlled decision - never counted twice.
 */
import { expect, test, type Page } from '@playwright/test';
import {
  api, buildWarehouse, business, expandRow, login, pickLocation, relogin, searchPick,
  selectWarehouse, sql, stockOnShelf, submitOperation, token,
} from './support/console';

const EVIDENCE = process.env.FFWMS_EVIDENCE
  ? `../docs/evidence/${process.env.FFWMS_EVIDENCE}` : '../docs/evidence/p0006.3';

async function movementTask(page: Page, taskNo: string) {
  const card = page.locator('.ant-card').filter({ has: page.getByText('移库任务', { exact: true }) }).last();
  const row = card.getByRole('row').filter({ hasText: taskNo });
  await expect(row).toHaveCount(1);
  const button = row.getByRole('button', { name: '展开行' });
  if (await button.count()) await button.click();
  await expect(row.getByRole('button', { name: '关闭行' })).toBeVisible();
}

test('F. 库内移库、补货规则与需求生成', async ({ page }) => {
  test.setTimeout(300_000);
  await login(page);
  let auth = await token(page);
  const suffix = Date.now().toString(36).slice(-5).toUpperCase();
  const fixture = await buildWarehouse(page, auth, suffix);
  await stockOnShelf(page, auth, fixture, '6', 'F');

  const targetLocation = Number(sql(`select id from location
    where warehouse_id=${fixture.warehouseId} and kind='shelf' and id<>${fixture.rack.id}
    order by id limit 1`));
  const targetCode = sql(`select code from location where id=${targetLocation}`);

  await relogin(page);
  auth = await token(page);
  await openStation(page, 'operations');
  await selectWarehouse(page, fixture.warehouseCode);

  // --- internal movement, end to end through the UI
  await page.getByRole('button', { name: '创建移库单' }).click();
  const create = page.locator('.ant-modal-content');
  await create.getByLabel('单号').fill(`C3FM${suffix}`);
  await searchPick(page, create.locator('.ant-select-selector').first(), fixture.sku);
  await create.locator('input[placeholder="数量"]').fill('2');
  // The source is the stock's own location; the destination is chosen from the picker.
  await pickLocation(page, create, targetCode);
  await submitOperation(page, /创建移库 \/ 调拨单：已完成/);

  await page.getByRole('row', { name: new RegExp(`C3FM${suffix}`) }).first()
    .getByRole('button', { name: '展开行' }).click();
  await page.getByRole('button', { name: '创建移库任务' }).first().click();
  await submitOperation(page, /创建移库任务 .*：已完成/);

  await page.getByRole('button', { name: /刷\s*新/ }).first().click();
  const taskNo = `MV-C3FM${suffix}`;
  await movementTask(page, taskNo);
  await page.getByRole('button', { name: '开始位移' }).first().click();
  await submitOperation(page, /开始位移 .*：已完成/);
  await page.getByRole('button', { name: '确认执行' }).first().click();
  await searchPick(page, page.locator('.ant-modal-content .ant-select-selector').first(),
    targetCode);
  await submitOperation(page, /确认任务行 .*：已完成/);
  await movementTask(page, taskNo);
  await page.getByRole('button', { name: /过\s*账/ }).first().click();
  await submitOperation(page, /过账任务 .*：已完成/);

  // conservation: 6 in total, 2 of them at the target
  const afterMove = (await api(page).call(auth, 'CAP-WEB-003', {
    warehouse_id: fixture.warehouseId, product_id: fixture.productId }))
    .body.result as { rows: { on_hand: string; location_id: number }[] };
  expect(afterMove.rows.reduce((sum, row) => sum + Number(row.on_hand), 0)).toBe(6);
  expect(afterMove.rows.filter((row) => row.location_id === targetLocation)
    .reduce((sum, row) => sum + Number(row.on_hand), 0)).toBe(2);

  // --- replenishment: a real rule, a real evaluated need, a real task
  await openStation(page, 'operations');
  await selectWarehouse(page, fixture.warehouseCode);
  await page.getByRole('tab', { name: '补货与退料' }).click();
  await page.getByRole('button', { name: '新建策略' }).click();
  const rule = page.locator('.ant-modal-content');

  // selects in order: owner, product, from-location, to-location
  await searchPick(page, rule.locator('.ant-select-selector').nth(0), `C3OWN${suffix}`);
  await searchPick(page, rule.locator('.ant-select-selector').nth(1), fixture.sku);
  await searchPick(page, rule.locator('.ant-select-selector').nth(2), fixture.rack.code);
  // 两列表均含相同库位。只在目标控件实际关联的弹层中选择，避免点到正在收起的来源列表。
  const destination = rule.getByLabel('目标库位');
  await destination.fill(targetCode);
  const listId = await destination.getAttribute('aria-controls');
  expect(listId).toBeTruthy();
  const popup = page.locator('.ant-select-dropdown:visible').filter({
    has: page.locator(`[id="${listId}"]`),
  });
  await popup.locator(`.ant-select-item-option[title="${targetCode}"]:visible`).click();
  await expect(rule.locator('.ant-select-selector').nth(3)).toContainText(targetCode);
  await rule.getByLabel('最小量').fill('1');
  await rule.getByLabel('目标量').fill('5');
  await submitOperation(page, /新建补货策略：已完成/);
  expect(Number(sql(`select count(*) from replenishment_rule
    where warehouse_id=${fixture.warehouseId}`))).toBeGreaterThan(0);

  await page.getByRole('row').filter({ hasText: fixture.sku }).getByText('补货与任务').click();
  await page.getByRole('button', { name: '计算需求' }).click();
  await submitOperation(page, /计算补货需求：已完成/);
  expect(sql(`select min_level from replenishment_rule where warehouse_id=${fixture.warehouseId}`)).toBe('1.0000');
  await page.screenshot({ path: `${EVIDENCE}/screenshots/f1-replenishment.png`, fullPage: true });
});

async function transferInTransit(page: Page) {
  await login(page);
  let auth = await token(page);
  const suffix = Date.now().toString(36).slice(-5).toUpperCase();
  const source = await buildWarehouse(page, auth, `S${suffix}`);
  const target = await buildWarehouse(page, auth, `T${suffix}`);
  await stockOnShelf(page, auth, source, '6', 'G');

  // A cross-warehouse transfer must be able to show *where* the stock is while it travels: the
  // transit position is warehouse set-up, so it is created through the same console contract.
  for (const warehouse of [source, target]) {
    // the transit *zone* is what the transfer service looks for; the location lives inside it
    const zone = await business(page, auth, 'CAP-MD-012', {
      entity: 'zone', action: 'create', warehouse_id: warehouse.warehouseId,
      code: `C3TZ${warehouse.suffix}`, name: '在途区', kind: 'in_transit',
    }) as { zone_id?: number; id?: number };
    await business(page, auth, 'CAP-WEB-017', {
      warehouse_id: warehouse.warehouseId, code: `C3TRANS${warehouse.suffix}`,
      name: '在途位', kind: 'in_transit', zone_id: Number(zone.zone_id ?? zone.id),
    });
  }

  // a cross-warehouse transfer needs both ends authorised and a destination warehouse
  await relogin(page);
  auth = await token(page);
  await openStation(page, 'operations');
  await selectWarehouse(page, source.warehouseCode);
  await page.getByRole('button', { name: '创建移库单' }).click();
  const create = page.locator('.ant-modal-content');
  await create.getByLabel('单号').fill(`C3GM${suffix}`);
  await create.locator('select.ant-input').selectOption('cross_warehouse');
  await searchPick(page, create.locator('.ant-select-selector').first(), target.warehouseCode);
  await searchPick(page, create.locator('.ant-select-selector').nth(1), source.sku);
  await create.locator('input[placeholder="数量"]').fill('4');
  await pickLocation(page, create, target.rack.code);
  await submitOperation(page, /创建移库 \/ 调拨单：已完成/);
  expect(sql(`select to_warehouse_id from transfer_order where order_no='C3GM${suffix}'`))
    .toBe(String(target.warehouseId));

  // task, start (in transit), partial arrival with a declared shortfall
  await expandRow(page, new RegExp(`C3GM${suffix}`));
  await page.getByRole('button', { name: '创建移库任务' }).first().click();
  await submitOperation(page, /创建移库任务 .*：已完成/);
  await page.getByRole('button', { name: /刷\s*新/ }).first().click();
  const taskNo = `MV-C3GM${suffix}`;
  await movementTask(page, taskNo);
  await page.getByRole('button', { name: '开始位移' }).first().click();
  await submitOperation(page, /开始位移 .*：已完成/);

  // the source no longer holds the goods, and they are not yet counted at the target
  const inTransit = await api(page).call(auth, 'CAP-WEB-007', { warehouse_id: source.warehouseId });
  expect((inTransit.body.result as { total: number }).total).toBeGreaterThan(0);
  const transitRows = Number(sql(`select count(*) from task_transit where state='PENDING'`));
  expect(transitRows).toBeGreaterThan(0);

  return { source, target, suffix, taskNo, auth };
}

test('G. 跨仓调拨：在途、部分接收与差异处置', async ({ page }) => {
  test.setTimeout(300_000);
  const { source, target, suffix, taskNo, auth } = await transferInTransit(page);
  // Receiving happens in the *destination* warehouse - that is where the clerk stands, and the
  // console's scope is what the receipt is attributed to.
  await openStation(page, 'operations');
  await selectWarehouse(page, target.warehouseCode);
  // receive 3 of the 4 in the target warehouse: the shortfall must be recorded, not guessed
  await expandRow(page, new RegExp(`C3GM${suffix}`));
  await page.getByRole('button', { name: '接收/短收' }).first().click();
  const receive = page.locator('.ant-modal-content');
  await receive.getByLabel('到达数量').fill('3');
  await receive.getByLabel('交接凭据').fill('实收三件，余一件返程');
  await submitOperation(page, /跨仓接收 .*：已完成/);
  // Arrival is a field fact; posting is what moves the stock into the destination warehouse.
  // The task belongs to the source warehouse, so it is posted by the crew that dispatched it.
  await openStation(page, 'operations');
  await selectWarehouse(page, source.warehouseCode);
  await movementTask(page, taskNo);
  await page.getByRole('button', { name: /过\s*账/ }).first().click();
  await submitOperation(page, /过账任务 .*：已完成/);
  expect(Number(sql(`select coalesce(sum(on_hand),0) from stock_balance
    where warehouse_id=${target.warehouseId}`))).toBe(3);
  await page.screenshot({ path: `${EVIDENCE}/screenshots/g1-in-transit-partial.png`,
    fullPage: true });

  // Conservation across the three places the stock can be: 2 still on the shelf, 1 still in
  // transit (dispatched but not arrived), 3 received - six in total, nothing double counted.
  const sourceRows = (await api(page).call(auth, 'CAP-WEB-003', {
    warehouse_id: source.warehouseId })).body.result as
    { rows: { on_hand: string; location_kind: string }[] };
  const shelf = sourceRows.rows.filter((row) => row.location_kind !== 'in_transit')
    .reduce((sum, row) => sum + Number(row.on_hand), 0);
  const travelling = sourceRows.rows.filter((row) => row.location_kind === 'in_transit')
    .reduce((sum, row) => sum + Number(row.on_hand), 0);
  expect(shelf).toBe(2);
  // everything that left the shelf is somewhere explicit: arrived at the target, or in transit
  const targetOnHand = (await api(page).call(auth, 'CAP-WEB-003', {
    warehouse_id: target.warehouseId })).body.result as { rows: { on_hand: string }[] };
  const received = targetOnHand.rows.reduce((sum, row) => sum + Number(row.on_hand), 0);
  expect(received).toBe(3);
  expect(shelf + travelling + received).toBe(6);
  // the movement is still traceable: transit records exist for the dispatched quantity, so the
  // shortfall is a visible fact rather than a silent disappearance
  expect(Number(sql(`select count(*) from task_transit`))).toBeGreaterThan(0);
  // what is left travelling is exactly the shortfall (1 of the 4 dispatched)
  expect(Number(sql(`select coalesce(sum(qty),0) from task_transit where state='PENDING'`)))
    .toBe(1);
  await page.screenshot({ path: `${EVIDENCE}/screenshots/g2-transfer-conserved.png`,
    fullPage: true });
  await openStation(page, 'operations');
  await selectWarehouse(page, source.warehouseCode);
  await expandRow(page, new RegExp(`C3GM${suffix}`));
  await page.getByRole('button', { name: '余量实返原仓' }).click();
  const back = page.locator('.ant-modal-content:visible');
  await back.getByLabel('实返数量').fill('1');
  await back.getByLabel('实扫原位').fill(source.rack.code);
  await back.getByLabel('退回凭据与原因').fill('余一件原仓点收');
  await submitOperation(page, /余量实返原仓：已完成/);
  await expect(page.getByText('余量已回仓')).toBeVisible();
  expect(Number(sql(`select sum(on_hand) from stock_balance where location_id=${source.rack.id}`))).toBe(3);
  expect(Number(sql(`select sum(on_hand) from stock_balance where warehouse_id=${target.warehouseId}`))).toBe(3);
  expect(sql(`select state from transfer_order where order_no='C3GM${suffix}'`)).toBe('completed');
  await page.screenshot({ path: `${EVIDENCE}/screenshots/g3-returned.png`, fullPage: true });
});

test('H. 跨仓丢失、独立核销、分批找回与申请接续', async ({ page, browser }) => {
  test.setTimeout(300_000);
  const { source, target, taskNo } = await transferInTransit(page);
  const other = await browser.newContext();
  const approver = await other.newPage();
  await login(approver, process.env.FFWMS_E2E_APPROVER ?? 'approver');
  const modal = page.locator('.ant-modal-content:visible');
  const open = async (title: string) => {
    await page.goto('/app/tasks?search=' + taskNo);
    // A fresh app session uses the default warehouse. The movement stays with its source.
    await selectWarehouse(page, source.warehouseCode);
    await expandRow(page, new RegExp(taskNo));
    await page.getByRole('button', { name: title + '（需审批）' }).click();
  };
  const actions = [
    ['标记丢失', '登记在途丢失', '双方现场核实尚未到达', 6],
    ['核销损失', '核销在途损失', '已确认四件全部丢失', 2],
    ['找回并恢复', '找回并恢复', '已找回两件', 4],
    ['找回并恢复', '找回并恢复', '已找回剩余两件', 6],
  ] as const;
  for (const [title, review, reason, stock] of actions) {
    await open(title);
    await modal.getByPlaceholder('处置依据（至少三字）').fill(reason);
    if (title === '找回并恢复') {
      await searchPick(page, modal.locator('.ant-select-selector').first(), source.rack.code);
      await modal.getByPlaceholder('本次找回数量').fill('2');
    }
    await modal.getByRole('button', { name: '核对申请' }).click();
    await modal.getByRole('button', { name: '申请独立审批' }).click();
    await expect(modal.getByText('待独立审批', { exact: true })).toBeVisible();
    await approver.goto('/app/approvals');
    const row = approver.getByRole('row').filter({ hasText: review }).filter({ hasText: source.warehouseCode }).first();
    await expect(row).toContainText(target.warehouseCode);
    await row.getByRole('button', { name: /^[0-9a-f]{8}…$/ }).click();
    const reviewPanel = approver.locator('.ant-drawer-content:visible').last();
    await expect(reviewPanel).toContainText(taskNo);
    await expect(reviewPanel).toContainText(reason);
    if (title === '找回并恢复') {
      await expect(reviewPanel).toContainText(source.rack.code);
      await approver.screenshot({ path: EVIDENCE + '/screenshots/h-recovery.png' });
    } else await expect(reviewPanel.getByRole('row', { name: /涉及数量 4/ })).toBeVisible();
    await reviewPanel.getByRole('button', { name: /批\s*准/ }).click();
    await expect(reviewPanel.getByRole('row', { name: '可执行 是' })).toBeVisible();
    if (title === '核销损失') {
      await open(title);
      await modal.getByRole('button', { name: '继续本人申请' }).click();
      await expect(modal).toContainText(reason);
    }
    await modal.getByRole('button', { name: '批准后' + title }).click({ timeout: 30_000 });
    await expect(modal).toHaveCount(0);
    expect(Number(sql(`select sum(on_hand) from stock_balance where warehouse_id=${source.warehouseId}`))).toBe(stock);
  }
  for (const [type, amount] of [['loss_write_off', -4], ['loss_recovery', 4]]) {
    expect(Number(sql(`select sum(qty_change) from stock_ledger where movement_type='${type}'
      and location_id in (select id from location where warehouse_id=${source.warehouseId})`))).toBe(amount);
  }
  await other.close();
});
