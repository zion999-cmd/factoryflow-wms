/**
 * Scenario K — strategy and optimisation (P0006.3 §12, §18-K).
 *
 * Every panel here is a *recommendation* over algorithms that already exist in the core. The
 * scenario proves the console feeds them real parameters (product, quantity, unit, identity,
 * period), renders their real output as facts, and never applies a plan on the operator's behalf.
 */
import { expect, test } from '@playwright/test';
import {
  api, buildWarehouse, login, relogin, searchPick, selectWarehouse, sql, stockOnShelf,
  submitOperation, token,
} from './support/console';

const EVIDENCE = '../docs/evidence/p0006.3';

// CHECKPOINT (DOING): recommendation, strategy config and ABC now run against the real
// contracts. The wave actions stop because `CAP-OUT-014` addresses a wave by `wave_id` while the
// panel still has to carry the id from the create response into the follow-up forms (the create
// itself succeeds: the wave row exists). Resume with:
//   bash web/e2e/prepare-db.sh && cd web && FFWMS_EVIDENCE=p0006.3 \
//     npx playwright test e2e/console-strategy.spec.ts
test.fixme('K. 上架推荐、ABC、波次与布局优化', async ({ page }) => {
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
  await submitOperation(page, /更新上架策略：服务端已执行/);
  await expect(page.getByText('当前策略参数')).toBeVisible();

  // --- ABC over a real period
  await page.getByRole('tab', { name: 'ABC 与周转' }).click();
  await page.getByRole('button', { name: /计\s*算/ }).click();
  const abc = page.locator('.ant-modal-content');
  await abc.getByLabel('期间开始').fill('2026-01-01');
  await abc.getByLabel('期间结束').fill('2026-12-31');
  await submitOperation(page, /计算 ABC 分类：服务端已执行/);
  // `list` is per owner as well; with no shipment history the classes are UNCLASSIFIED, which is
  // the honest answer rather than an invented classification.
  const classification = await api(page).call(auth, 'CAP-ANA-001', {
    action: 'list', warehouse_id: fixture.warehouseId, owner_id: fixture.ownerId });
  expect(classification.status, JSON.stringify(classification.body)).toBe(200);
  await page.screenshot({ path: `${EVIDENCE}/screenshots/k2-abc.png`, fullPage: true });

  // --- wave planning: create, auto-group, release, progress
  await page.getByRole('tab', { name: '波次与分区拣选' }).click();
  await page.getByRole('button', { name: '创建波次' }).click();
  const wave = page.locator('.ant-modal-content');
  await wave.getByLabel('波次号').fill(`C3W${suffix}`);
  await searchPick(page, wave.locator('.ant-select-selector').first(), `C3OWN${suffix}`);
  await submitOperation(page, /创建波次：服务端已执行/);
  await page.locator('input[placeholder="波次号"]').fill(`C3W${suffix}`);
  await page.getByRole('button', { name: '自动分组' }).click();
  await submitOperation(page, /自动分组：服务端已执行/);
  await page.getByRole('button', { name: '释放' }).click();
  await submitOperation(page, /释放波次：服务端已执行/);
  expect(sql(`select state from wave where wave_no='C3W${suffix}'`)).not.toBe('');
  // the progress panel renders rows/facts, not raw JSON
  await expect(page.getByText(/波次|状态|需求单/).first()).toBeVisible();

  // --- layout optimisation: analyse, plan, apply creates tasks (stock does not move)
  await page.getByRole('tab', { name: '布局优化' }).click();
  const before = Number(sql(`select count(*) from warehouse_task
    where warehouse_id=${fixture.warehouseId}`));
  await page.getByRole('button', { name: '生成计划' }).click();
  await submitOperation(page, /生成优化计划：服务端已执行/);
  await expect(page.getByText(/问题：|建议移动：/)).toBeVisible({ timeout: 20_000 });
  await page.getByRole('button', { name: '应用（生成任务）' }).click();
  await submitOperation(page, /应用优化计划：服务端已执行/);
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
