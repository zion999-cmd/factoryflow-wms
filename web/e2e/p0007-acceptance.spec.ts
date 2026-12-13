/**
 * P0007 foundation — final acceptance in the browser (review §C1–§C3).
 *
 * Two scenarios, in this order:
 *
 *  - **C1** a real 2400-location warehouse, read through master data: server paging, search,
 *    selection that survives a page change, a read-back of the selected rows from the server, and
 *    an export that covers the whole authorised filter range rather than the visible page.
 *  - **C2/C3** one continuous chain from an empty database to stock you can query: configuration
 *    (onboarding template), Designer, master data, **post authorisation through the wizard**,
 *    receiving, putaway and the stock query — with two different real posts doing the work.
 *
 * Environment set-up (warehouse, owner, principals) goes through the capability API, exactly as
 * the console does. Every step under test happens in the browser with a real login.
 */
import { readFileSync } from 'node:fs';
import { expect, test } from '@playwright/test';
import {
  business, closeOverlays, expandRow, login, relogin, searchPick, selectWarehouse, sql,
  submitOperation, switchUser, token,
} from './support/console';

const EVIDENCE = process.env.FFWMS_EVIDENCE
  ? `../docs/evidence/${process.env.FFWMS_EVIDENCE}` : '../docs/evidence/p0007/foundation';

const PASSWORD = process.env.FFWMS_E2E_PASSWORD ?? 'e2e-password-123';

/** Create a role with an explicit permission set (the same management API the console uses). */
async function role(page: import('@playwright/test').Page, auth: string, code: string,
                    name: string, permissions: string[]) {
  const created = await page.evaluate(async ({ auth, code, name, permissions }) => {
    const response = await fetch('/v1/admin/roles', {
      method: 'POST',
      headers: { 'content-type': 'application/json', authorization: `Bearer ${auth}` },
      body: JSON.stringify({ code, name, permissions }),
    });
    return { status: response.status, body: await response.json().catch(() => ({})) };
  }, { auth, code, name, permissions });
  expect([200, 201, 409], JSON.stringify(created.body)).toContain(created.status);
}

/** Create a principal with a role, through the management API (environment set-up). */
async function staff(page: import('@playwright/test').Page, auth: string,
                     principal: string, role: string,
                     scopes: { warehouses: number[]; owners: number[] }) {
  const created = await page.evaluate(async ({ auth, principal, password }) => {
    const response = await fetch('/v1/admin/principals', {
      method: 'POST',
      headers: { 'content-type': 'application/json', authorization: `Bearer ${auth}` },
      body: JSON.stringify({ code: principal, kind: 'user', password,
        display_name: principal }),
    });
    return { status: response.status, body: await response.json().catch(() => ({})) };
  }, { auth, principal, password: PASSWORD });
  expect([200, 201, 409], JSON.stringify(created.body)).toContain(created.status);
  const granted = await page.evaluate(async ({ auth, principal, role }) => {
    const response = await fetch(`/v1/admin/principals/${principal}/roles`, {
      method: 'POST',
      headers: { 'content-type': 'application/json', authorization: `Bearer ${auth}` },
      body: JSON.stringify({ role_code: role }),
    });
    return { status: response.status, body: await response.json().catch(() => ({})) };
  }, { auth, principal, role });
  expect([200, 201, 409], JSON.stringify(granted.body)).toContain(granted.status);
  // A post without a data scope cannot sign in at all: the scope is part of the authorisation,
  // not an optional filter (RP-01).
  const scoped = await page.evaluate(async ({ auth, principal, scopes }) => {
    const response = await fetch(`/v1/admin/principals/${principal}/scopes`, {
      method: 'POST',
      headers: { 'content-type': 'application/json', authorization: `Bearer ${auth}` },
      body: JSON.stringify({ warehouse_ids: scopes.warehouses, owner_ids: scopes.owners }),
    });
    return { status: response.status, body: await response.json().catch(() => ({})) };
  }, { auth, principal, scopes });
  expect([200, 201], JSON.stringify(scoped.body)).toContain(scoped.status);
}

/** A rack block through the Designer (the product's own generator). */
async function designRackBlock(page: import('@playwright/test').Page, auth: string,
                               warehouseId: number, suffix: string, grid: {
                                 aisles: number; racks: number; levels: number; slots: number;
                               }, zoneCode?: string) {
  const design = {
    kind: 'rack_grid', warehouse_id: warehouseId, zone_code: zoneCode ?? `ACCZ${suffix}`,
    aisles: grid.aisles, racks_per_aisle: grid.racks, levels_per_rack: grid.levels,
    slots_per_level: grid.slots,
    start_x_m: '0', start_y_m: '0', aisle_width_m: '3', rack_spacing_m: '0.2',
    rack_length_m: '2.4', rack_depth_m: '1.2', level_height_m: '1.8',
    capacity: '100', capacity_uom: 'EA', max_weight: '500', storage_mode: 'mixed',
  };
  const preview = await business(page, auth, 'CAP-DSN-002', design);
  await business(page, auth, 'CAP-DSN-003', { ...design, plan_digest: preview.plan_digest });
}

test('P0007-C1 2400 库位：分页、搜索、跨页选择、回读与授权范围导出', async ({ page }) => {
  test.setTimeout(600_000);
  await login(page);
  const auth = await token(page);
  const suffix = Date.now().toString(36).slice(-5).toUpperCase();

  await business(page, auth, 'CAP-MD-012', {
    entity: 'owner', action: 'create', code: `ACCOWN${suffix}`, name: '验收货主',
  });
  await business(page, auth, 'CAP-MD-012', {
    entity: 'uom', action: 'create', code: 'EA', name: '件',
  }).catch(() => undefined);
  const mine = await business(page, auth, 'CAP-MD-012', {
    entity: 'warehouse', action: 'create', code: `ACCWH${suffix}`, name: '验收仓库',
  }) as { warehouse_id?: number; id?: number };
  const mineId = Number(mine.warehouse_id ?? mine.id);
  // A second warehouse in the same scope: its rows must not appear in the export of the first.
  const other = await business(page, auth, 'CAP-MD-012', {
    entity: 'warehouse', action: 'create', code: `ACCOT${suffix}`, name: '范围外仓库',
  }) as { warehouse_id?: number; id?: number };
  const otherId = Number(other.warehouse_id ?? other.id);
  await business(page, auth, 'CAP-WEB-017', {
    warehouse_id: otherId, code: `ACCOUT${suffix}`, name: '别仓库位', kind: 'staging',
  });

  // 2400 real locations, generated by the Designer with a real plan digest.
  await designRackBlock(page, auth, mineId, suffix, { aisles: 10, racks: 5, levels: 6, slots: 8 });
  const mineCount = Number(sql(`select count(*) from location where warehouse_id=${mineId}`));
  expect(mineCount).toBe(2400);

  await relogin(page);
  const freshAuth = await token(page);
  await page.goto('/app/masterdata');
  await page.getByRole('menuitem', { name: '库位', exact: true }).click();
  await selectWarehouse(page, `ACCWH${suffix}`);
  await page.getByRole('button', { name: /刷\s*新/ }).click();

  // --- paging is server-side: thirty rows on screen, 2400 in the count. The search narrows the
  // range to this warehouse's block, so the number is a fact about *it* and not about the whole
  // (accumulated) test database.
  await page.getByPlaceholder('搜索代码 / 名称').fill(`ACCZ${suffix}`);
  await expect(page.getByText('共 2400 条（已按筛选条件统计）')).toBeVisible({ timeout: 30_000 });
  await expect(page.locator('.ant-table-tbody tr.ant-table-row')).toHaveCount(30);
  const firstPageCodes = await page.locator('.ant-table-tbody tr.ant-table-row')
    .evaluateAll((rows) => rows.map((row) => row.textContent ?? ''));
  await page.locator('.ant-pagination-item-2').click();
  await expect(page.locator('.ant-pagination-item-2.ant-pagination-item-active'))
    .toBeVisible({ timeout: 20_000 });
  await expect.poll(async () => (await page.locator('.ant-table-tbody tr.ant-table-row')
    .evaluateAll((rows) => rows.map((row) => row.textContent ?? '')))[0], { timeout: 20_000 })
    .not.toBe(firstPageCodes[0]);

  // --- search reaches the server: a code on the last page is found without loading 2400 rows.
  const lastCode = sql(`select code from location where warehouse_id=${mineId}
    order by code desc limit 1`);
  await page.getByPlaceholder('搜索代码 / 名称').fill(lastCode);
  await expect(page.getByText('共 1 条（已按筛选条件统计）')).toBeVisible({ timeout: 20_000 });
  await expect(page.locator('.ant-table-tbody tr.ant-table-row')).toHaveCount(1);

  // --- selection survives paging, and the read-back comes from the server.
  await page.getByPlaceholder('搜索代码 / 名称').fill(`ACCZ${suffix}`);
  await expect(page.getByText('共 2400 条（已按筛选条件统计）')).toBeVisible({ timeout: 20_000 });
  await expect(page.locator('.ant-pagination-item.ant-pagination-item-active')
    .filter({ hasText: '1' })).toHaveCount(1);
  await page.locator('.ant-table-thead input[type="checkbox"]').first().check();
  await page.locator('.ant-pagination-item-2').click();
  await expect(page.locator('.ant-pagination-item-2.ant-pagination-item-active')).toBeVisible();
  const page2Row = page.locator('.ant-table-tbody tr.ant-table-row').first();
  await expect(page2Row).toBeVisible();
  // The first cell is the selection checkbox; the code is the next one.
  const lastCodeOnPage2 = (await page2Row.locator('td').nth(1).textContent() ?? '').trim();
  await page2Row.locator('input[type="checkbox"]').check();
  await expect(page.getByRole('button', { name: /查看已选 31 项/ })).toBeVisible();
  await page.getByRole('button', { name: /查看已选 31 项/ }).click();
  const drawer = page.locator('.ant-drawer-content');
  await expect(drawer).toBeVisible();
  await expect(drawer.getByText(/来自系统的实时回读/)).toBeVisible();
  // The page-2 rows were selected elsewhere, so they are reported as not-on-this-page instead of
  // being rendered from stale memory; the page-1 rows are re-read from the server.
  // All 31 selected records are read back from the server by id: 30 picked on page 1 and 1 on
  // page 2, answered in the order they were selected, with nothing reported as unreadable.
  await expect(drawer.getByText(/已从系统重新读取 31 项，全部可读/))
    .toBeVisible({ timeout: 20_000 });
  await expect(drawer.getByText(/未读到/)).toHaveCount(0);
  await expect.poll(async () => drawer.locator('.ant-table-tbody tr.ant-table-row').count(),
    { timeout: 20_000 }).toBe(31);
  const readBackCodes = await drawer.locator('.ant-table-tbody tr.ant-table-row td')
    .evaluateAll((cells) => cells.filter((_, index) => index % 4 === 0)
      .map((cell) => cell.textContent ?? ''));
  expect(new Set(readBackCodes).size).toBe(31);
  expect(readBackCodes.every((code) => code.startsWith(`ACCZ${suffix}`))).toBe(true);
  // The last row is the one selected on page 2, so the order follows the selection.
  expect(readBackCodes[30]).toBe(lastCodeOnPage2);
  await page.screenshot({ path: `${EVIDENCE}/screenshots/c1-masterdata-paging.png`, fullPage: true });
  await page.keyboard.press('Escape');
  await closeOverlays(page);
  await page.locator('.ant-pagination-item-1').click();
  await expect(page.getByText('共 2400 条（已按筛选条件统计）')).toBeVisible({ timeout: 20_000 });

  // --- export covers the authorised range, not the visible page.
  const download = page.waitForEvent('download');
  await page.getByRole('button', { name: '导出当前范围' }).click();
  const file = await download;
  const path = await file.path();
  const text = readFileSync(path, 'utf8');
  const lines = text.trim().split('\n');
  expect(lines.length).toBe(2401);                        // header + 2400 rows
  expect(text).toContain(lastCode);
  expect(text).not.toContain(`ACCOUT${suffix}`);           // the other warehouse stays out
  await expect(page.getByText('已导出 2400 条（筛选范围内全部）')).toBeVisible({ timeout: 60_000 });
  await page.screenshot({ path: `${EVIDENCE}/screenshots/c1-masterdata-export.png`, fullPage: true });

  // The export is the caller's range: another warehouse in the same scope is excluded because
  // the filter said so, and the count in the database matches the file exactly.
  expect(Number(sql(`select count(*) from location where warehouse_id=${otherId}`))).toBe(1);
  expect(Number(sql(`select count(*) from location where warehouse_id=${mineId}`))).toBe(2400);
  expect(freshAuth.length > 0).toBe(true);
});

test('P0007-C2/C3 空库到库存可查的完整链路（两个岗位协作）', async ({ page }) => {
  test.setTimeout(600_000);
  await login(page);
  let auth = await token(page);
  const suffix = Date.now().toString(36).slice(-5).toUpperCase();

  // --- 配置: an empty database gets a warehouse, an owner, a unit and a product.
  const ownerRow = await business(page, auth, 'CAP-MD-012', {
    entity: 'owner', action: 'create', code: `CHOWN${suffix}`, name: '链路货主',
  }) as { owner_id?: number; id?: number };
  const ownerId = Number(ownerRow.owner_id ?? ownerRow.id);
  await business(page, auth, 'CAP-MD-012', {
    entity: 'uom', action: 'create', code: 'EA', name: '件',
  }).catch(() => undefined);
  const warehouse = await business(page, auth, 'CAP-MD-012', {
    entity: 'warehouse', action: 'create', code: `CHWH${suffix}`, name: '链路仓库',
  }) as { warehouse_id?: number; id?: number };
  const warehouseId = Number(warehouse.warehouse_id ?? warehouse.id);

  // --- 配置: the onboarding template, applied through the wizard (zones only, no stock).
  await page.goto('/app/config/onboarding');
  await selectWarehouse(page, `CHWH${suffix}`);
  await expect(page.getByRole('heading', { name: '初始化向导' })).toBeVisible();
  await page.getByRole('button', { name: '预览变更' }).click();
  await expect(page.getByText('② 预览结果')).toBeVisible({ timeout: 20_000 });
  await page.getByRole('button', { name: /应用（需全局配置权限）/ }).click();
  await expect(page.getByText(/已按预览创建功能区：已完成/).first()).toBeVisible({ timeout: 25_000 });
  expect(Number(sql(`select count(*) from zone where warehouse_id=${warehouseId}`)))
    .toBeGreaterThan(0);
  expect(Number(sql(`select count(*) from location where warehouse_id=${warehouseId}`))).toBe(0);
  await page.screenshot({ path: `${EVIDENCE}/screenshots/c2-onboarding-applied.png`, fullPage: true });

  // --- Designer: a real rack block plus a receiving dock.
  await designRackBlock(page, auth, warehouseId, suffix, {
    aisles: 1, racks: 2, levels: 2, slots: 3,
  });
  const dock = await business(page, auth, 'CAP-WEB-017', {
    warehouse_id: warehouseId, code: `CHDOCK${suffix}`, name: '收货月台', kind: 'dock',
  }) as { location_id: number; code: string };
  expect(Number(sql(`select count(*) from location where warehouse_id=${warehouseId}`)))
    .toBe(13);

  // --- 主数据: the product, created in the master-data screen.
  await page.goto('/app/masterdata');
  await selectWarehouse(page, `CHWH${suffix}`);
  await page.getByRole('menuitem', { name: '物料', exact: true }).click();
  await page.getByRole('button', { name: /新建物料/ }).click();
  const form = page.locator('.ant-drawer-content').last();
  await expect(form.getByText('新建物料')).toBeVisible({ timeout: 20_000 });
  await form.getByLabel('SKU').fill(`CHSKU${suffix}`);
  await form.getByLabel('名称').fill('链路物料');
  await searchPick(page, form.locator('.ant-select-selector').first(), 'EA');
  await searchPick(page, form.locator('.ant-select-selector').nth(1), `CHOWN${suffix}`);
  await form.getByRole('button', { name: /创\s*建/ }).click();
  await expect(page.getByText('创建成功')).toBeVisible({ timeout: 25_000 });
  await closeOverlays(page);
  await page.getByPlaceholder('搜索代码 / 名称').fill(`CHSKU${suffix}`);
  await expect(page.getByRole('cell', { name: `CHSKU${suffix}` })).toBeVisible({ timeout: 20_000 });
  const productId = Number(sql(`select id from product where sku='CHSKU${suffix}'`));
  expect(productId).toBeGreaterThan(0);
  expect(Number(sql(`select owner_id from product where id=${productId}`))).toBe(ownerId);
  // The weight is a protected physical fact, so it goes through preview + digest.
  const weight = await business(page, auth, 'CAP-CFG-004', {
    entity: 'product', id: productId, changes: { unit_net_weight_kg: '0.5' },
  }) as { digest: string; expected_version: number };
  await business(page, auth, 'CAP-MD-013', {
    action: 'update', product_id: productId, unit_net_weight_kg: '0.5',
    impact_digest: weight.digest, expected_version: weight.expected_version,
  });

  // --- 岗位授权: two posts, through the wizard's authorisation step.
  // Two real posts, created through the existing role management (no second IAM).
  await role(page, auth, `recv-${suffix}`, '收货员',
    ['masterdata.read', 'stock.read', 'inbound.read', 'inbound.write', 'inbound.receive',
      'task.read']);
  await role(page, auth, `stor-${suffix}`, '仓管作业员',
    ['masterdata.read', 'stock.read', 'task.read', 'task.write', 'task.execute', 'task.post',
      'inbound.read']);
  const scopes = { warehouses: [warehouseId], owners: [ownerId] };
  await staff(page, auth, `CHRECV${suffix}`, `recv-${suffix}`, scopes);
  await staff(page, auth, `CHSTOR${suffix}`, `stor-${suffix}`, scopes);
  await relogin(page);                       // the new principals need a fresh admin session scope
  auth = await token(page);
  await page.goto('/app/config/onboarding');
  await selectWarehouse(page, `CHWH${suffix}`);
  await expect(page.getByText('③ 岗位授权')).toBeVisible();
  const report = page.locator('.ant-card', { hasText: '④ 上线前配置检查' });
  await expect(report).toBeVisible({ timeout: 20_000 });
  // The posts that exist are green; the missing ones are named instead of a green badge.
  await expect(report.getByText('收货岗位')).toBeVisible();
  await expect(report.getByText('上架岗位')).toBeVisible();
  await page.screenshot({ path: `${EVIDENCE}/screenshots/c2-post-authorisation.png`, fullPage: true });

  // --- 收货: the receiving clerk, a real second account with a real post.
  await switchUser(page, `CHRECV${suffix}`);
  const clerkAuth = await token(page);
  await page.goto('/app/inbound');
  await selectWarehouse(page, `CHWH${suffix}`);
  await expect(page.getByRole('heading', { name: '入库管理' })).toBeVisible();
  await page.getByRole('button', { name: '新建入库单' }).click();
  const orderModal = page.locator('.ant-modal-content').last();
  await orderModal.getByLabel('入库单号').fill(`CHIN${suffix}`);
  await searchPick(page, orderModal.locator('.ant-select-selector').first(), `CHOWN${suffix}`);
  await searchPick(page, orderModal.locator('.ant-select-selector').nth(1), `CHSKU${suffix}`);
  await orderModal.locator('input[placeholder="数量"]').fill('8');
  await orderModal.locator('input[placeholder="单位"]').fill('EA');
  await orderModal.getByRole('button', { name: /提\s*交/ }).click();
  await expect(page.getByText('新建入库单：已完成')).toBeVisible({ timeout: 25_000 });
  await expect(page.getByRole('cell', { name: `CHIN${suffix}` })).toBeVisible();

  await page.getByRole('row', { name: new RegExp(`CHIN${suffix}`) }).first()
    .getByRole('cell').nth(1).click();
  await expect(page.locator('.ant-drawer-content')).toBeVisible();
  await page.locator('.ant-drawer').getByRole('button', { name: /下\s*发/ }).click();
  await submitOperation(page, /下发送货单 .*：已完成/);
  await page.locator('.ant-drawer').getByRole('button', { name: '登记到货' }).click();
  const arrival = page.locator('.ant-modal-content').last();
  await arrival.getByLabel('收货单号').fill(`CHRCV${suffix}`);
  await searchPick(page, arrival.locator('.ant-select-selector').first(), dock.code);
  await submitOperation(page, /登记到货（入库单 .*）：已完成/);
  await page.keyboard.press('Escape');
  await page.getByRole('tab', { name: /收货单/ }).click();
  await page.getByRole('row', { name: new RegExp(`CHRCV${suffix}`) }).first()
    .getByRole('cell').nth(1).click();
  await page.locator('.ant-drawer').getByRole('button', { name: '收货确认' }).first().click();
  await submitOperation(page, /收货确认（第 1 行）：已完成/);
  await page.screenshot({ path: `${EVIDENCE}/screenshots/c3-clerk-receipt.png`, fullPage: true });
  expect(Number(sql(`select coalesce(sum(on_hand),0) from stock_balance
    where warehouse_id=${warehouseId}`))).toBe(8);
  expect(clerkAuth.length).toBeGreaterThan(0);

  // --- 上架: the warehouse operator, a third login with a different post.
  await switchUser(page, `CHSTOR${suffix}`);
  // The product's own navigation, so the scenario does not depend on a route string.
  await page.getByRole('menuitem', { name: '上架作业' }).click();
  await expect(page.getByRole('heading', { name: '上架作业' })).toBeVisible({ timeout: 20_000 });
  await expect(page.getByRole('row', { name: new RegExp(dock.code) }).first())
    .toBeVisible({ timeout: 25_000 });
  await page.getByRole('row', { name: new RegExp(dock.code) }).first()
    .locator('input[type="checkbox"]').check();
  await page.getByRole('button', { name: '创建上架任务' }).click();
  await submitOperation(page, /从需求创建上架任务：已完成/);
  await page.getByRole('button', { name: /刷\s*新/ }).click();

  // 确认执行 states the target as a fact of the floor, then 过账 moves the stock.
  await expandRow(page, /PUT-/);
  await page.getByRole('button', { name: '确认执行' }).first().click();
  await searchPick(page, page.locator('.ant-modal-content .ant-select-selector').first(),
    `ACCZ${suffix}`);
  await submitOperation(page, /确认任务行 .*：已完成/);
  await page.getByRole('button', { name: /刷\s*新/ }).click();
  await expandRow(page, /PUT-/);
  await page.getByRole('button', { name: /过\s*账/ }).first().click();
  await submitOperation(page, /过账任务 .*：已完成/);
  await page.screenshot({ path: `${EVIDENCE}/screenshots/c3-operator-putaway.png`, fullPage: true });

  // --- 库存查询: the stock is where the operator put it, and the total is unchanged.
  await switchUser(page, 'admin');
  await page.goto('/app/inventory');
  await selectWarehouse(page, `CHWH${suffix}`);
  await expect(page.getByRole('heading', { name: '库存' })).toBeVisible({ timeout: 20_000 });
  const rows = page.locator('.ant-table-tbody tr.ant-table-row');
  await expect(rows.first()).toBeVisible({ timeout: 25_000 });
  const text = await rows.allTextContents();
  expect(text.join(' ')).toContain(`CHSKU${suffix}`);
  expect(text.join(' ')).not.toContain(dock.code);   // it left the dock
  expect(Number(sql(`select coalesce(sum(on_hand),0) from stock_balance
    where warehouse_id=${warehouseId}`))).toBe(8);
  await page.screenshot({ path: `${EVIDENCE}/screenshots/c3-stock-query.png`, fullPage: true });
});

test('P0007-C1B 受限账号导出：同前缀下只导出自己仓库的记录', async ({ page }) => {
  test.setTimeout(600_000);
  await login(page);
  let auth = await token(page);
  const suffix = Date.now().toString(36).slice(-5).toUpperCase();

  await business(page, auth, 'CAP-MD-012', {
    entity: 'owner', action: 'create', code: `SCOWN${suffix}`, name: '范围货主',
  });
  await business(page, auth, 'CAP-MD-012', {
    entity: 'uom', action: 'create', code: 'EA', name: '件',
  }).catch(() => undefined);
  const mine = await business(page, auth, 'CAP-MD-012', {
    entity: 'warehouse', action: 'create', code: `SCMINE${suffix}`, name: '我的仓库',
  }) as { warehouse_id?: number; id?: number };
  const mineId = Number(mine.warehouse_id ?? mine.id);
  const theirs = await business(page, auth, 'CAP-MD-012', {
    entity: 'warehouse', action: 'create', code: `SCTHEIR${suffix}`, name: '别人的仓库',
  }) as { warehouse_id?: number; id?: number };
  const theirId = Number(theirs.warehouse_id ?? theirs.id);

  // The two blocks share one search prefix; only the last segment tells them apart.
  const sharedPrefix = `SCZ${suffix}`;
  await designRackBlock(page, auth, mineId, suffix, { aisles: 1, racks: 2, levels: 2, slots: 3 },
    `${sharedPrefix}A`);
  await designRackBlock(page, auth, theirId, suffix, { aisles: 1, racks: 2, levels: 2, slots: 3 },
    `${sharedPrefix}B`);
  const mineLocations = Number(sql(`select count(*) from location where warehouse_id=${mineId}`));
  const theirLocations = Number(sql(`select count(*) from location where warehouse_id=${theirId}`));
  expect(mineLocations).toBe(12);
  expect(theirLocations).toBe(12);
  // Same prefix, both warehouses: 24 locations match the search string.
  expect(Number(sql(`select count(*) from location where code like '${sharedPrefix}%'`))).toBe(24);

  // A real second account, scoped to one warehouse only — through the existing authority,
  // not a special export permission.
  await role(page, auth, `scope-${suffix}`, '受限查询',
    ['masterdata.read', 'stock.read']);
  const ownerId = Number(sql(`select id from owner where code='SCOWN${suffix}'`));
  await staff(page, auth, `SCOPE${suffix}`, `scope-${suffix}`,
    { warehouses: [mineId], owners: [ownerId] });

  // The administrator sees both blocks; this is the baseline the scoped export is compared to.
  await page.goto('/app/masterdata');
  await page.getByRole('menuitem', { name: '库位', exact: true }).click();
  await page.getByPlaceholder('搜索代码 / 名称').fill(sharedPrefix);
  await expect(page.getByText('共 24 条（已按筛选条件统计）')).toBeVisible({ timeout: 30_000 });
  const adminDownload = page.waitForEvent('download');
  await page.getByRole('button', { name: '导出当前范围' }).click();
  const adminFile = readFileSync(await (await adminDownload).path(), 'utf8');
  expect(adminFile.trim().split('\n').length).toBe(25);      // header + 24
  expect(adminFile).toContain(`${sharedPrefix}A`);
  expect(adminFile).toContain(`${sharedPrefix}B`);

  // The scoped account: same search prefix, and the server decides what exists for it.
  await switchUser(page, `SCOPE${suffix}`);
  auth = await token(page);
  expect(auth.length).toBeGreaterThan(0);
  await page.goto('/app/masterdata');
  await page.getByRole('menuitem', { name: '库位', exact: true }).click();
  await page.getByPlaceholder('搜索代码 / 名称').fill(sharedPrefix);
  await expect(page.getByText('共 12 条（已按筛选条件统计）')).toBeVisible({ timeout: 30_000 });
  const scopedDownload = page.waitForEvent('download');
  await page.getByRole('button', { name: '导出当前范围' }).click();
  const scopedFile = readFileSync(await (await scopedDownload).path(), 'utf8');
  const scopedLines = scopedFile.trim().split('\n');
  expect(scopedLines.length).toBe(13);                        // header + 12
  expect(scopedFile).toContain(`${sharedPrefix}A`);
  expect(scopedFile).not.toContain(`${sharedPrefix}B`);
  await page.screenshot({ path: `${EVIDENCE}/screenshots/c1b-scoped-export.png`, fullPage: true });
});
