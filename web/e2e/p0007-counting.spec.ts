import { openStation } from './support/console';
import { expect, test } from '@playwright/test';
import {
  api, buildWarehouse, business, login, openRow, relogin, searchPick, selectWarehouse, sql,
  stockOnShelf, submitOperation, switchUser, token,
} from './support/console';
import { role, staff } from './support/staff';

const evidence = process.env.FFWMS_EVIDENCE
  ? `../docs/evidence/${process.env.FFWMS_EVIDENCE}` : '../docs/evidence/p0007/counting';

test('盘点闭环：库区计划、分派认领、盲盘实盘、复核、独立审批、过账、关单与进度准确率', async ({ browser, page }) => {
  test.setTimeout(300_000);
  const failures: string[] = [];
  page.on('response', (response) => {
    if (response.status() >= 500) failures.push(new URL(response.url()).pathname);
  });
  await login(page);
  const suffix = Date.now().toString(36).slice(-5).toUpperCase();
  const auth = await token(page);
  const f = await buildWarehouse(page, auth, suffix);
  await stockOnShelf(page, auth, f, '6', 'CNT');
  await relogin(page);
  const admin = await token(page);

  // Roles & staff (environment set-up through the same management API the admin screen uses).
  const counterCode = `cnt${suffix}`;
  const reviewerCode = `rev${suffix}`;
  const managerCode = `mgr${suffix}`;
  const scopes = { warehouses: [f.warehouseId], owners: [f.ownerId] };
  await role(page, admin, `rc${suffix}`, '盘点员' + suffix, ['count.execute']);
  await role(page, admin, `rr${suffix}`, '复核员' + suffix, ['count.review', 'count.read']);
  await role(page, admin, `rm${suffix}`, '盘点主管' + suffix,
    ['count.write', 'count.read', 'count.execute', 'count.approve', 'count.post', 'stock.read']);
  await staff(page, admin, counterCode, `rc${suffix}`, scopes);
  await staff(page, admin, reviewerCode, `rr${suffix}`, scopes);
  await staff(page, admin, managerCode, `rm${suffix}`, scopes);

  // ---- manager opens a zone plan through the console (server resolves the scope + items)
  await switchUser(page, managerCode);
  await openStation(page, 'counting');
  await selectWarehouse(page, f.warehouseCode);
  await expect(page.getByRole('heading', { name: '盘点管理' })).toBeVisible();
  await page.getByRole('button', { name: '开启盘点' }).click();
  const modal = page.locator('.ant-modal-content');
  await modal.getByLabel('计划号').fill(`CNT${suffix}`);
  await modal.locator('.ant-form-item').filter({ hasText: '盘点范围' })
    .locator('select').selectOption('zone');
  await searchPick(page, modal.locator('.ant-select-selector').first(), `C3Z${suffix}`);
  await submitOperation(page, /开启盘点计划：已完成/);
  await expect(page.getByRole('cell', { name: `CNT${suffix}` })).toBeVisible();
  const planId = Number(sql(`select id from count_plan where plan_no='CNT${suffix}'`));
  // one booked identity on the rack + one explicit empty-location check for every other slot
  const itemCount = Number(sql(`select count(*) from count_item where plan_id=${planId}`));
  expect(itemCount).toBeGreaterThan(1);
  expect(Number(sql(`select count(*) from count_item where plan_id=${planId}
    and identity_id is null`))).toBe(itemCount - 1);

  // ---- assign to the counter
  await openRow(page, `CNT${suffix}`);
  const drawer = page.locator('.ant-drawer-content');
  await drawer.getByRole('button', { name: '分派盘点任务' }).click();
  const assign = page.locator('.ant-modal-content');
  await assign.getByLabel('被分派人账号').fill(counterCode);
  await submitOperation(page, /分派盘点 .*：已完成/);
  expect(sql(`select assigned_to from count_plan where id=${planId}`)).toBe(counterCode);

  // ---- the counter claims the task and records counts on the BLIND workbench
  await switchUser(page, counterCode);
  await openStation(page, 'counting');
  await selectWarehouse(page, f.warehouseCode);
  await expect(page.getByRole('heading', { name: '盘点执行' })).toBeVisible();
  await expect(page.getByRole('cell', { name: `CNT${suffix}` }).first()).toBeVisible();
  await page.getByRole('button', { name: '进入执行' }).first().click();
  await page.getByRole('button', { name: '认领任务' }).click();
  await submitOperation(page, /认领盘点 .*：已完成/);
  await expect(page.getByText('应盘 ' + itemCount + ' 项')).toBeVisible();
  // blind: the execution screen never prints a book quantity or a difference
  const blindText = await page.locator('body').innerText();
  expect(blindText).not.toContain('账面');
  expect(blindText).not.toContain('差异');
  await page.screenshot({ path: `${evidence}/screenshots/worklist-blind.png`,
    fullPage: true, animations: 'disabled' });

  // 发现实物时，盘点员能用现场编码查身份，无需查询库存数量。
  await page.getByRole('button', { name: '发现未入账实物' }).click();
  const finding = page.locator('.ant-modal-content');
  await finding.locator('select').first().selectOption({ index: 1 });
  await finding.getByPlaceholder('现场物料编码').fill(f.sku);
  await finding.getByRole('combobox').and(finding.locator('input')).click();
  await expect(page.locator('.ant-select-dropdown:visible').getByText(f.sku, { exact: false }).first()).toBeVisible();
  await page.keyboard.press('Escape');
  await page.locator('.ant-modal-close').click();
  await expect(finding).toBeHidden();

  // empty-location checks are real items: verify every one of them as 0
  for (let index = 0; index < itemCount - 1; index += 1) {
    const emptyRow = page.locator('tr').filter({ hasText: '空库位核实' })
      .filter({ has: page.getByRole('button', { name: '录入实盘' }) }).first();
    await emptyRow.getByRole('button', { name: '录入实盘' }).click();
    const emptyModal = page.locator('.ant-modal-content');
    await expect(emptyModal.locator('input[placeholder="实盘数量"]')).toHaveValue('0');
    await submitOperation(page, /空库位核实.*：已完成/);
  }
  // and record the observed quantity of the booked identity (book 6, counted 4)
  await page.getByRole('button', { name: '录入实盘' }).first().click();
  const record = page.locator('.ant-modal-content');
  await record.locator('input[placeholder="实盘数量"]').fill('4');
  await record.getByLabel('证据引用（可选）').fill('现场清点');
  await submitOperation(page, /录入实盘（.*）：已完成/);
  await expect(page.getByText('待盘 0 项')).toBeVisible();
  // the counter's view still shows no book figure after recording
  expect(await page.locator('body').innerText()).not.toContain('账面');

  // ---- reviewer reviews the variance under their own login
  await switchUser(page, reviewerCode);
  await openStation(page, 'counting');
  await selectWarehouse(page, f.warehouseCode);
  await openRow(page, `CNT${suffix}`);
  const reviewDrawer = page.locator('.ant-drawer-content');
  await reviewDrawer.getByRole('tab', { name: /差异与调整/ }).click();
  await expect(reviewDrawer.getByText(/差异与调整（1）/)).toBeVisible({ timeout: 20_000 });
  await reviewDrawer.getByRole('button', { name: /复\s*核/ }).first().click();
  const review = page.locator('.ant-modal-content');
  await review.getByLabel('差异原因').fill('现场破损');
  await review.getByLabel('证据引用（可选）').fill('照片-01');
  await submitOperation(page, /复核差异：已完成/);
  expect(sql(`select reviewed_by from count_variance where plan_id=${planId}`))
    .toBe(reviewerCode);

  // ---- manager requests the independent approval on the same variance
  await switchUser(page, managerCode);
  await openStation(page, 'counting');
  await selectWarehouse(page, f.warehouseCode);
  await openRow(page, `CNT${suffix}`);
  const managerDrawer = page.locator('.ant-drawer-content');
  await managerDrawer.getByRole('tab', { name: /差异与调整/ }).click();
  await managerDrawer.getByRole('button', { name: '申请调整审批' }).first().click();
  await expect(managerDrawer.getByText('待独立审批').first()).toBeVisible({ timeout: 20_000 });

  // ---- an independent approver approves in their own session
  const approverContext = await browser.newContext();
  const approverPage = await approverContext.newPage();
  await login(approverPage, process.env.FFWMS_E2E_APPROVER ?? 'approver');
  await approverPage.getByRole('menuitem', { name: '审批中心' }).click();
  await approverPage.getByRole('button', { name: /^[0-9a-f]{8}…$/ }).first().click();
  await approverPage.getByRole('button', { name: /批\s*准/ }).click();
  await expect(approverPage.locator('.ant-drawer').getByText('可执行')).toBeVisible();
  await approverContext.close();

  // ---- manager executes the approved adjustment and posts it through the posting engine
  await expect(managerDrawer.getByText('已批准，可执行').first()).toBeVisible({ timeout: 30_000 });
  await managerDrawer.getByRole('button', { name: '批准后生成调整' }).click();
  await expect(managerDrawer.getByRole('button', { name: '过账调整' })).toBeVisible({
    timeout: 30_000 });
  await managerDrawer.getByRole('button', { name: '过账调整' }).click();
  await submitOperation(page, /过账盘点调整：已完成/);
  const current = await token(page);
  const stock = await api(page).call(current, 'CAP-WEB-003', {
    warehouse_id: f.warehouseId, product_id: f.productId });
  expect(stock.status, JSON.stringify(stock.body)).toBe(200);
  const onHand = (stock.body.result as { rows: { on_hand: string }[] }).rows
    .reduce((sum, row) => sum + Number(row.on_hand), 0);
  expect(onHand).toBe(4);
  expect(sql(`select state from count_adjustment where plan_id=${planId}`)).toBe('posted');
  expect(Number(sql(`select count(*) from stock_ledger sl join location l on l.id=sl.location_id
    where l.warehouse_id=${f.warehouseId} and sl.movement_type='count_adjustment'`))).toBe(1);

  // ---- progress and accuracy from the final effective result
  await managerDrawer.getByRole('tab', { name: '进度与准确率' }).click();
  await expect(managerDrawer.getByText('EA：0/1 项相符 · 0.00%')).toBeVisible({
    timeout: 20_000 });
  await expect(managerDrawer.getByText(`4 / 4 / 0`)).toBeVisible();
  await page.screenshot({ path: `${evidence}/screenshots/progress-accuracy.png`,
    fullPage: true, animations: 'disabled' });

  // ---- normal close: everything counted and settled; only this plan's holds are released
  await managerDrawer.getByRole('button', { name: '关闭并释放冻结' }).click();
  await submitOperation(page, /关闭盘点 .*：已完成/);
  expect(sql(`select state from count_plan where id=${planId}`)).toBe('closed');
  expect(Number(sql(`select count(*) from count_scope where plan_id=${planId}
    and state <> 'released'`))).toBe(0);
  expect(Number(sql(`select count(*) from stock_hold where count_scope_id in
    (select id from count_scope where plan_id=${planId}) and state='open'`))).toBe(0);
  await page.screenshot({ path: `${evidence}/screenshots/closed.png`,
    fullPage: true, animations: 'disabled' });
  expect(failures).toEqual([]);
});

test('交接空库位后只显示本人的实盘并默认进入复盘', async ({ page }) => {
  await login(page);
  const suffix = Date.now().toString(36).slice(-6).toUpperCase();
  const f = await buildWarehouse(page, await token(page), suffix);
  await relogin(page);
  const admin = await token(page);
  const next = 'next' + suffix;
  await role(page, admin, 'cc' + suffix, '接班盘点员' + suffix, ['count.execute']);
  await staff(page, admin, next, 'cc' + suffix, { warehouses: [f.warehouseId], owners: [f.ownerId] });
  const planNo = 'RE' + suffix;
  const plan = await business(page, admin, 'CAP-CNT-001', {
    warehouse_id: f.warehouseId, plan_no: planNo, locations: [f.rack.id],
  });
  await business(page, admin, 'CAP-CNT-002', {
    plan_id: plan.plan_id, location_id: f.rack.id, counted_qty: '0', evidence_ref: '上一班原始凭据',
  });
  await business(page, admin, 'CAP-CNT-014', { plan_id: plan.plan_id, assignee: next });
  await switchUser(page, next);
  await openStation(page, 'counting');
  await selectWarehouse(page, f.warehouseCode);
  await page.getByRole('row').filter({ hasText: planNo }).getByRole('button', { name: '进入执行' }).click();
  const row = page.getByRole('row').filter({ hasText: '空库位核实' });
  await expect(row).toBeVisible();
  await expect(row).not.toContainText('第 1 轮');
  await row.getByRole('button', { name: /复\s*盘/ }).click();
  await submitOperation(page, /空库位核实.*：已完成/);
  await expect(row).toContainText('第 2 轮');
  expect(sql(`select string_agg(state, ',' order by round) from count_result where plan_id=${plan.plan_id}`))
    .toBe('superseded,counted');
});
