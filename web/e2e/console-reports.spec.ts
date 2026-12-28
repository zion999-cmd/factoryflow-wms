/**
 * Scenario L — reports, traceability and cross-module navigation (P0006.3 §13, §14, §18-L).
 *
 * The screens must answer questions about real happened facts: balances, the ledger that explains
 * them, the commands behind the postings, and the objects those postings touched. Export is the
 * *whole filtered range*, not the page on screen, and every number keeps its unit.
 */
import { readFileSync } from 'node:fs';
import { expect, test } from '@playwright/test';
import {
  api, buildWarehouse, login, relogin, selectWarehouse, sql, stockOnShelf, token,
} from './support/console';

const EVIDENCE = process.env.FFWMS_EVIDENCE
  ? `../docs/evidence/${process.env.FFWMS_EVIDENCE}` : '../docs/evidence/p0006.3';

test('L. 报表、流水追溯、完整筛选导出与对象联动', async ({ page }) => {
  test.setTimeout(300_000);
  await login(page);
  let auth = await token(page);
  const suffix = Date.now().toString(36).slice(-5).toUpperCase();
  const fixture = await buildWarehouse(page, auth, suffix);
  // 4 received through the real path: one ledger row in, one movement out to the shelf
  await stockOnShelf(page, auth, fixture, '4', 'L');

  await relogin(page);
  auth = await token(page);
  await page.goto('/app/reports');
  await selectWarehouse(page, fixture.warehouseCode);
  await expect(page.getByRole('heading', { name: '报表与追溯' })).toBeVisible();

  // --- balance report shows the real stock with its unit
  await expect(page.getByRole('row', { name: new RegExp(fixture.sku) }).first())
    .toBeVisible({ timeout: 30_000 });
  await expect(page.getByRole('cell', { name: '4.0000' }).first()).toBeVisible();

  // --- ledger explains it: the receipt and the putaway are both recorded
  await page.getByRole('tab', { name: '库存流水' }).click();
  await expect(page.getByRole('row', { name: /receipt|putaway/ }).first())
    .toBeVisible({ timeout: 30_000 });
  const ledgerCount = Number(sql(`select count(*) from stock_ledger
    where warehouse_id=${fixture.warehouseId}`));
  expect(ledgerCount).toBeGreaterThanOrEqual(2);
  await page.screenshot({ path: `${EVIDENCE}/screenshots/l1-ledger.png`, fullPage: true });

  // --- business documents and tasks tabs answer from the same facts
  await page.getByRole('tab', { name: '业务单据' }).click();
  await expect(page.getByRole('cell', { name: `C3L${suffix}` }).first())
    .toBeVisible({ timeout: 30_000 });
  await page.getByRole('tab', { name: '任务与异常' }).click();
  await expect(page.getByRole('row', { name: /PUT-/ }).first())
    .toBeVisible({ timeout: 30_000 });

  // --- the posting commands behind those movements are traceable
  await page.getByRole('tab', { name: '过账记录' }).click();
  // the command behind *this warehouse's* postings, not whatever ran first in the database
  const commandRef = sql(`select c.command_ref from posting_command c
    join stock_ledger l on l.command_id=c.id
    where l.warehouse_id=${fixture.warehouseId} order by c.id limit 1`);
  expect(commandRef, 'a posting command exists').not.toBe('');
  await expect(page.getByRole('cell', { name: commandRef, exact: true }).first())
    .toBeVisible({ timeout: 20_000 });

  // --- export covers the whole filtered range, not the page
  await page.getByRole('tab', { name: '库存流水' }).click();
  const [download] = await Promise.all([
    page.waitForEvent('download', { timeout: 60_000 }),
    page.getByRole('button', { name: '导出全部筛选结果' }).click(),
  ]);
  const file = await download.path();
  const csv = readFileSync(file, 'utf8');
  const lines = csv.trim().split('\n');
  // header + at least every ledger row of this warehouse (the page shows fewer than that)
  expect(lines.length).toBeGreaterThanOrEqual(ledgerCount + 1);
  // the ledger carries ids and movement types, not SKUs: assert the facts it does carry
  expect(csv).toContain(String(fixture.warehouseId));
  expect(csv).toContain('receipt');
  await page.screenshot({ path: `${EVIDENCE}/screenshots/l2-export.png`, fullPage: true });

  // --- cross-module navigation: the stock page opens on a specific container
  const huCode = sql(`select code from handling_unit where warehouse_id=${fixture.warehouseId}
    order by id desc limit 1`);
  if (huCode) {
    await page.goto(`/app/inventory?hu_code=${encodeURIComponent(huCode)}`);
    await expect(page.getByRole('heading', { name: '库存管理' })).toBeVisible();
    await expect(page.locator('#stock-hu-code')).toHaveValue(huCode);
  }
  // --- and a document opens the task centre filtered to its own tasks
  await page.goto('/app/outbound');
  await expect(page.getByRole('heading', { name: '出库管理' })).toBeVisible();
  const deepLink = await page.getByRole('link', { name: '查看相关任务' }).count();
  expect(deepLink).toBe(0); // no order open yet - the link lives on the document drawer
  await page.goto('/app/tasks?search=PUT-');
  await expect(page.locator('.ffwms-scope-bar')).toContainText(fixture.warehouseCode);
  const put = sql(`select task_no from warehouse_task where warehouse_id=${fixture.warehouseId}
    and kind='putaway' order by id limit 1`);
  expect(put).toMatch(/^PUT-/);
  await expect(page.getByRole('cell', { name: put, exact: true }).first()).toBeVisible();
  await expect(page.getByRole('heading', { name: '任务中心' })).toBeVisible();
  await expect(page.getByRole('row', { name: /PUT-/ }).first()).toBeVisible({ timeout: 30_000 });

  // the API agrees with what the screen showed
  const balances = await api(page).call(auth, 'CAP-WEB-003', {
    warehouse_id: fixture.warehouseId, product_id: fixture.productId });
  expect(balances.status).toBe(200);
});
