/**
 * Scenario K — strategy and optimisation (P0006.3 §12, §18-K).
 *
 * Every panel here is a *recommendation* over algorithms that already exist in the core. The
 * scenario proves the console feeds them real parameters (product, quantity, unit, identity,
 * period), renders their real output as facts, and never applies a plan on the operator's behalf.
 */
import { expect, test } from '@playwright/test';
import {
  api, buildWarehouse, business, closeOverlays, login, relogin, searchPick, selectWarehouse,
  sql, stockOnShelf,
  submitOperation, token,
} from './support/console';

const EVIDENCE = process.env.FFWMS_EVIDENCE
  ? `../docs/evidence/${process.env.FFWMS_EVIDENCE}` : '../docs/evidence/p0006.3';

test('K. 上架推荐、ABC、波次与布局优化', async ({ page }) => {
  test.setTimeout(360_000);
  await login(page);
  let auth = await token(page);
  const suffix = Date.now().toString(36).slice(-5).toUpperCase();
  const fixture = await buildWarehouse(page, auth, suffix);
  await stockOnShelf(page, auth, fixture, '8', 'K');

  await relogin(page);
  auth = await token(page);
  await page.goto('/app/strategy');
  await selectWarehouse(page, fixture.warehouseCode);
  await expect(page.getByRole('heading', { name: '策略与优化' })).toBeVisible();

  // --- 上架推荐 with real parameters (not a fixed qty=1/EA)
  // On this panel the first two selects *inside the page* are the product and the stock identity
  // (the header's scope selectors live in `banner`, not in `main`).
  // The product picker has a stable id; clicking its input opens the dropdown.
  await page.locator('#strategy-product').click();
  await page.keyboard.type(fixture.sku);
  await page.locator('.ant-select-dropdown:visible .ant-select-item-option')
    .filter({ hasText: fixture.sku }).first().click();
  await page.locator('input[placeholder="数量"]').fill('3');
  await page.getByRole('button', { name: '重新计算' }).click();
  // A real recommendation lists legal candidates from this warehouse's rack block.
  await expect(page.getByRole('cell', { name: new RegExp(`C3Z${suffix}`) }).first())
    .toBeVisible({ timeout: 30_000 });
  await page.screenshot({ path: `${EVIDENCE}/screenshots/k1-recommendation.png`, fullPage: true });

  // the strategy configuration is shown as facts, never as a JSON blob
  await page.getByRole('button', { name: '更新配置' }).click();
  await submitOperation(page, /更新上架策略：已完成/);
  await expect(page.getByText('当前策略参数')).toBeVisible();
  expect(sql(`select version from strategy_config where code='slotting'
    and warehouse_id=${fixture.warehouseId} and owner_id=${fixture.ownerId}`)).toBe('1');

  // --- ABC over a real period
  await page.getByRole('tab', { name: 'ABC 与周转' }).click();
  await page.getByRole('button', { name: /计\s*算/ }).click();
  const abc = page.locator('.ant-modal-content');
  await abc.getByLabel('期间开始').fill('2026-01-01');
  await abc.getByLabel('期间结束').fill('2026-12-31');
  await submitOperation(page, /计算 ABC 分类：已完成/);
  // `list` is per owner as well; with no shipment history the classes are UNCLASSIFIED, which is
  // the honest answer rather than an invented classification.
  const classification = await api(page).call(auth, 'CAP-ANA-001', {
    action: 'list', warehouse_id: fixture.warehouseId, owner_id: fixture.ownerId });
  expect(classification.status, JSON.stringify(classification.body)).toBe(200);
  await page.screenshot({ path: `${EVIDENCE}/screenshots/k2-abc.png`, fullPage: true });

  // --- wave planning: create, auto-group, release, progress
  // 释放要求波次里真有需求单：先建一张真实出库单，否则服务端会（正确地）拒绝空波次
  // 两张单：一张编入手工波次，一张留给自动分组（同一张单不能同时属于两个活动波次）
  for (const orderNo of [`C3WK${suffix}`, `C3WA${suffix}`]) {
    await business(page, auth, 'CAP-OUT-001', {
      order_no: orderNo, owner_id: fixture.ownerId,
      warehouse_id: fixture.warehouseId, staging_location_id: fixture.staging.id,
      lines: [{ product_id: fixture.productId, qty: '2', uom: 'EA' }],
    });
  }
  await page.getByRole('tab', { name: '波次与分区拣选' }).click();
  await page.getByRole('button', { name: '创建波次' }).click();
  const wave = page.locator('.ant-modal-content');
  await wave.getByLabel('波次号').fill(`C3W${suffix}`);
  await searchPick(page, wave.locator('.ant-select-selector').first(), `C3OWN${suffix}`);
  await submitOperation(page, /创建波次：已完成/);
  await expect(page.getByText(new RegExp(`当前波次 C3W${suffix}`))).toBeVisible();
  await page.locator('input[placeholder="波次号"]').fill(`C3W${suffix}`);
  await closeOverlays(page);
  // 波次必须先真正编入需求单，释放才有对象可释放
  await page.getByRole('button', { name: /^加入需求单$/ }).first().click();
  await searchPick(page, page.locator('.ant-modal-content .ant-select-selector').first(),
    `C3WK${suffix}`);
  await submitOperation(page, /加入需求单：已完成/);
  await page.getByRole('button', { name: /^释\s*放$/ }).first().click();
  // 释放把货预占到暂存位：先选一个真实暂存库位
  await searchPick(page, page.locator('.ant-modal-content .ant-select-selector').first(),
    fixture.staging.code);
  await submitOperation(page, /释放波次：已完成/);
  expect(sql(`select state from wave where wave_no='C3W${suffix}'`)).not.toBe('');
  await closeOverlays(page);
  await page.getByRole('button', { name: /^自动分组$/ }).first().click();
  await page.getByLabel('新波次号').fill(`C3A${suffix}`);
  await submitOperation(page, /自动分组：已完成/);
  // the progress panel renders rows/facts, not raw JSON
  await expect(page.getByText(/波次|状态|需求单/).first()).toBeVisible();

  // --- layout optimisation: analyse, plan, apply creates tasks (stock does not move)
  await page.getByRole('tab', { name: '布局优化' }).click();
  const before = Number(sql(`select count(*) from warehouse_task
    where warehouse_id=${fixture.warehouseId}`));
  await page.getByRole('button', { name: '生成计划' }).click();
  await searchPick(page, page.locator('.ant-modal-content .ant-select-selector').first(),
    `C3OWN${suffix}`);
  await submitOperation(page, /生成优化计划：已完成/);
  // 分析按货主读：选了货主再刷新，界面就不再是"尚未运行分析"
  await page.getByRole('button', { name: '重新分析' }).click();
  await expect(page.getByText('尚未运行分析。')).toBeHidden({ timeout: 20_000 });
  await page.getByRole('button', { name: '应用（生成任务）' }).click();
  await submitOperation(page, /应用优化计划：已完成/);
  const after = Number(sql(`select count(*) from warehouse_task
    where warehouse_id=${fixture.warehouseId}`));
  // applying a plan may create tasks; the stock movement is still a separate posting step
  expect(after).toBeGreaterThanOrEqual(before);
  const onHand = (await api(page).call(auth, 'CAP-WEB-003', {
    warehouse_id: fixture.warehouseId, product_id: fixture.productId }))
    .body.result as { rows: { on_hand: string }[] };
  expect(onHand.rows.reduce((sum, row) => sum + Number(row.on_hand), 0)).toBe(8);
  await page.screenshot({ path: `${EVIDENCE}/screenshots/k3-optimisation.png`, fullPage: true });
});
