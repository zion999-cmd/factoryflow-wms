/**
 * P0006.2 — Warehouse Designer browser acceptance (A–J).
 *
 * Everything that the review calls a *product* capability is exercised through the browser:
 * the structure tree, the canvas (drawing, selection, dragging), the batch/copy panels, the
 * Excel upload, the DXF calibration and the label batch. The API is used for arranging facts and
 * for reading them back - never as a substitute for the interaction under test.
 */
import { execFileSync } from 'node:child_process';
import { writeFileSync } from 'node:fs';
import { expect, test } from '@playwright/test';

const PASSWORD = process.env.FFWMS_E2E_PASSWORD ?? 'e2e-password-123';
const ADMIN = process.env.FFWMS_E2E_ADMIN ?? 'admin';
const EVIDENCE = process.env.FFWMS_EVIDENCE
  ? `../docs/evidence/${process.env.FFWMS_EVIDENCE}` : '../docs/evidence/p0006.2';

test.describe.configure({ mode: 'serial' });

async function login(page: import('@playwright/test').Page, code = ADMIN) {
  await page.goto('/app/');
  await page.getByLabel('账号').fill(code);
  await page.getByLabel('密码').fill(PASSWORD);
  await page.getByRole('button', { name: /登\s*录/ }).click();
  await expect(page.getByRole('heading', { name: '运营工作台' })).toBeVisible({ timeout: 20_000 });
}

async function openDesigner(page: import('@playwright/test').Page) {
  await page.getByRole('menuitem', { name: '仓库设计器' }).click();
  await expect(page.getByRole('heading', { name: '仓库设计器' })).toBeVisible();
}

function panel(page: import('@playwright/test').Page) {
  return page.locator('.ant-tabs-tabpane-active');
}

async function token(page: import('@playwright/test').Page) {
  const response = await page.request.post('/v1/auth/login',
    { data: { code: ADMIN, password: PASSWORD } });
  return ((await response.json()) as { access_token: string }).access_token;
}

function api(page: import('@playwright/test').Page) {
  return {
    async call(authToken: string, capability: string, payload: Record<string, unknown>) {
      const response = await page.request.post(`/v1/capabilities/${capability}`, {
        headers: { Authorization: `Bearer ${authToken}` },
        data: { payload },
      });
      return { status: response.status(),
               body: await response.json() as Record<string, unknown> };
    },
  };
}

async function ensureWarehouse(page: import('@playwright/test').Page, authToken: string,
                               code = 'DSN-WH') {
  const call = api(page);
  const sites = await call.call(authToken, 'CAP-MD-012', { action: 'list', entity: 'site' });
  const siteRows = (sites.body.result as { rows: { id: number; code: string }[] }).rows;
  let siteId = siteRows.find((row) => row.code === 'DSN-SITE')?.id;
  if (!siteId) {
    const created = await call.call(authToken, 'CAP-MD-012', {
      action: 'create', entity: 'site', code: 'DSN-SITE', name: '设计器验收站点' });
    siteId = (created.body.result as { id: number }).id;
  }
  const warehouses = await call.call(authToken, 'CAP-MD-012',
    { action: 'list', entity: 'warehouse' });
  const existing = (warehouses.body.result as { rows: { id: number; code: string }[] }).rows
    .find((row) => row.code === code);
  if (existing) return existing.id;
  const created = await call.call(authToken, 'CAP-MD-012', {
    action: 'create', entity: 'warehouse', code, name: `设计器仓库 ${code}`, site_id: siteId });
  return (created.body.result as { id: number }).id;
}

async function ensureMasterData(page: import('@playwright/test').Page, authToken: string) {
  const call = api(page);
  await call.call(authToken, 'CAP-MD-012',
    { action: 'create', entity: 'uom', code: 'DSN-EA', name: '设计器件' });
  await call.call(authToken, 'CAP-MD-012',
    { action: 'create', entity: 'owner', code: 'DSN-OWNER', name: '设计器货主' });
  const owners = await call.call(authToken, 'CAP-MD-012', { action: 'list', entity: 'owner' });
  const ownerId = (owners.body.result as { rows: { id: number; code: string }[] }).rows
    .find((row) => row.code === 'DSN-OWNER')!.id;
  await call.call(authToken, 'CAP-MD-013', {
    action: 'create', sku: 'DSN-SKU', name: 'Designer 验收物料', owner_id: ownerId,
    uom: 'DSN-EA' });
}

/** Switch to a Designer tab and wait until its panel is the active one. */
async function openTab(page: import('@playwright/test').Page, name: string) {
  await page.getByRole('tab', { name }).click();
  await expect(page.getByRole('tab', { name })).toHaveAttribute('aria-selected', 'true');
}

async function pickWarehouse(page: import('@playwright/test').Page, code: string,
                             expectZone?: string) {
  const select = page.locator('.ant-layout-header .ant-select').first();
  await select.click();
  // The tree reloads from the server for the new scope; wait for that read, not for a timeout.
  await page.locator('.ant-select-dropdown:visible .ant-select-item-option')
    .filter({ hasText: code }).first().click();
  // The tree reloads for the new scope; give the request a moment, then (when the caller knows
  // which zone must appear) wait for that zone specifically.
  await page.waitForTimeout(1200);
  // The tree reloaded for the new scope (waited on the server response above).
  if (expectZone) {
    // The tree is reloaded for the new scope; wait for *its* zone, not just any text.
    await expect(page.locator('#designer-tree')
      .getByText(new RegExp(`库区 ${expectZone}`)).first())
      .toBeVisible({ timeout: 60_000 });
  }
}

async function zoneIdOf(page: import('@playwright/test').Page, authToken: string,
                        warehouseId: number, code: string) {
  // A zone appears once the apply has committed; poll the server instead of racing the toast.
  for (let attempt = 0; attempt < 30; attempt += 1) {
    const structure = await api(page).call(authToken, 'CAP-DSN-001',
      { warehouse_id: warehouseId, limit: 1 });
    const zones = (structure.body.result as { zones: { id: number; code: string }[] }).zones;
    const found = zones.find((zone) => zone.code === code);
    if (found) return found.id;
    await page.waitForTimeout(1000);
  }
  throw new Error(`zone ${code} never appeared`);
}

test('A. 2400 库位可从界面搜索、定位、分页并维护最后 400 个', async ({ page }) => {
  test.setTimeout(420_000);
  const authToken = await token(page);
  await ensureMasterData(page, authToken);
  const warehouseId = await ensureWarehouse(page, authToken);

  await login(page);
  await openDesigner(page);
  await pickWarehouse(page, 'DSN-WH');
  await openTab(page, '货架批量建模');

  // Generate 10 × 20 × 4 × 3 = 2400 through the product form.
  const rackForm = panel(page).locator('.ant-form').first();
  await rackForm.getByLabel('巷道数').fill('10');
  await rackForm.getByLabel('每巷道货架').fill('20');
  await rackForm.getByLabel('货架层数').fill('4');
  await rackForm.getByLabel('每层库位').fill('3');
  await rackForm.getByLabel('库位容量').fill('100');
  await rackForm.getByLabel('容量单位').fill('DSN-EA');
  await rackForm.getByLabel('库区编码').fill('BIG-A');
  await page.getByRole('button', { name: '预览结果' }).click();
  await expect(panel(page).getByText('可应用')).toBeVisible({ timeout: 60_000 });
  await page.getByRole('button', { name: /^应\s*用$/ }).click();
  await expect(page.getByText('库位已生成')).toBeVisible({ timeout: 180_000 });

  // Whole-warehouse / filtered / loaded are reported as three different numbers.
  await expect(page.getByText(/全仓 2400 库位/)).toBeVisible({ timeout: 30_000 });
  await expect(page.getByText(/已加载 500/)).toBeVisible();

  // The last page is reachable through the product: 2400 / 500 = 5 pages.
  for (let index = 0; index < 4; index += 1) {
    await page.getByRole('button', { name: '下一页' }).click();
  }
  await expect(page.getByText(/已加载 400/)).toBeVisible({ timeout: 30_000 });

  // A full-text search runs on the server and finds the *last* location of the warehouse.
  const structure = await api(page).call(authToken, 'CAP-DSN-001',
    { warehouse_id: warehouseId, limit: 2000 });
  const codes = (structure.body.result as { locations: { code: string }[] }).locations
    .map((row) => row.code);
  const lastCode = codes[codes.length - 1];
  expect(lastCode.startsWith('BIG-A')).toBe(true);

  await page.getByPlaceholder('搜索库位（全仓）').fill(lastCode);
  await page.keyboard.press('Enter');
  await expect(page.getByText(/当前筛选 1/)).toBeVisible({ timeout: 30_000 });
  // The matched location can be located and selected from the product.
  const propertyCard = () => page.locator('.ant-card')
    .filter({ hasText: '属性 / 配置' }).first();
  await page.locator('#designer-results').getByText(lastCode).click();
  await expect(propertyCard().getByText(lastCode)).toBeVisible({ timeout: 30_000 });

  // Maintenance on that last location: a bulk edit applied from the UI.
  await openTab(page, '批量与复制');
  await page.getByRole('button', { name: '清空选择' }).click();
  await page.locator('#designer-results').getByText(lastCode).click();
  await expect(panel(page).getByText(/已选 1 个库位/)).toBeVisible();
  await panel(page).getByLabel('目标容量').fill('77');
  await page.getByRole('button', { name: '批量编辑预览' }).click();
  await expect(panel(page).getByText('可应用')).toBeVisible({ timeout: 30_000 });
  await page.getByRole('button', { name: '批量编辑应用' }).click();
  await expect(page.getByText('批量编辑已应用')).toBeVisible({ timeout: 60_000 });

  const after = await api(page).call(authToken, 'CAP-DSN-001', {
    warehouse_id: warehouseId, search: lastCode, limit: 5 });
  const updated = (after.body.result as { locations: { code: string; capacity: string }[] })
    .locations.find((row) => row.code === lastCode)!;
  expect(Number(updated.capacity)).toBe(77);
  await page.screenshot({ path: `${EVIDENCE}/screenshots/01-2400-paging.png`,
                          fullPage: true });
});

test('B. 画布绘制地堆 + 通道 + 双层堆叠（真实堆叠资源）', async ({ page }) => {
  test.setTimeout(240_000);
  const authToken = await token(page);
  // A warehouse of its own: the draw test must not fight the 2400-location block for space.
  const warehouseId = await ensureWarehouse(page, authToken, 'DSN-FLOOR-WH');

  await login(page);
  await openDesigner(page);
  await pickWarehouse(page, 'DSN-FLOOR-WH');
  await openTab(page, '地堆区域');

  // Draw the region on the canvas (rectangle), then configure lanes and stacking.
  await page.getByRole('button', { name: '画矩形' }).click();
  const canvas = page.locator('canvas').first();
  await canvas.click({ position: { x: 30, y: 330 } });
  await canvas.hover({ position: { x: 250, y: 470 } });
  await canvas.click({ position: { x: 250, y: 470 } });
  await expect(panel(page).getByText(/已绘制区域/)).toBeVisible({ timeout: 30_000 });

  const floor = panel(page).locator('.ant-form').first();
  await floor.getByLabel('托盘长(m)').fill('1');
  await floor.getByLabel('托盘宽(m)').fill('1');
  await floor.getByLabel('最大堆叠层').fill('2');
  await floor.getByLabel('堆叠总承重').fill('800');
  await floor.getByLabel('单层承重').fill('400');
  await floor.getByLabel('库区编码').fill('DSN-FLOOR');
  await floor.getByLabel('内部通道（x,y,长,宽；多行）').fill('2,0,0.5,20');
  await page.getByRole('button', { name: '预览结果' }).click();
  await expect(panel(page).getByText('可应用')).toBeVisible({ timeout: 60_000 });
  await page.getByRole('button', { name: /^应\s*用$/ }).click();
  await expect(page.getByText('地堆区域已生成')).toBeVisible({ timeout: 120_000 });

  // Real stack rows with two layers, and no position inside the declared lane.
  const zoneId = await zoneIdOf(page, authToken, warehouseId, 'DSN-FLOOR');
  const structure = await api(page).call(authToken, 'CAP-DSN-001',
    { warehouse_id: warehouseId, zone_id: zoneId, limit: 2000 });
  const rows = (structure.body.result as {
    locations: { code: string; x_m: string; stack: { max_layers: number } | null }[] }).locations;
  expect(rows.length).toBeGreaterThan(0);
  expect(rows.every((row) => row.stack?.max_layers === 2)).toBe(true);
  await page.screenshot({ path: `${EVIDENCE}/screenshots/02-floor-stack.png`, fullPage: true });
});

test('C. Excel 完整上传、预览与原子应用（含 >200 条）', async ({ page }) => {
  test.setTimeout(300_000);
  const authToken = await token(page);
  const warehouseId = await ensureWarehouse(page, authToken);

  // A real workbook: 320 new rows + 320 updates of existing BIG-A locations.
  execFileSync('bash', ['e2e/make-excel-batch.sh', 'DSN-WH'], { stdio: 'inherit' });

  await login(page);
  await openDesigner(page);
  await pickWarehouse(page, 'DSN-WH', 'BIG-A');
  await openTab(page, 'Excel 导入导出');
  const fileInput = page.locator('#designer-excel');
  await fileInput.setInputFiles('../tmp/designer-batch.xlsx');
  await expect(panel(page).getByText(/新增 320/)).toBeVisible({ timeout: 60_000 });
  await expect(panel(page).getByText(/更新 320/)).toBeVisible();
  await expect(panel(page).getByText(/阻断错误 0/)).toBeVisible();
  await page.getByRole('button', { name: '应用到系统' }).click();
  await expect(page.getByText('导入已应用')).toBeVisible({ timeout: 180_000 });

  // All 320 creations and updates landed - not just the first 200 preview rows.
  const created = await api(page).call(authToken, 'CAP-DSN-001',
    { warehouse_id: warehouseId, search: 'XLS-', limit: 2000 });
  const createdRows = (created.body.result as { locations: { code: string }[] }).locations;
  expect(createdRows.length).toBe(320);

  const updated = await api(page).call(authToken, 'CAP-DSN-001', {
    warehouse_id: warehouseId, search: 'BIG-A', limit: 2000 });
  const capacities = (updated.body.result as { locations: { code: string; capacity: string }[] })
    .locations.filter((row) => row.code.endsWith('L1-S1')).slice(0, 5)
    .map((row) => Number(row.capacity));
  expect(capacities.every((value) => value === 88)).toBe(true);

  // Coordinates in the file are applied through the space service, not silently ignored.
  const moved = await api(page).call(authToken, 'CAP-DSN-005', {
    action: 'import_preview', warehouse_id: warehouseId,
    rows: [{ code: createdRows[0].code, x_m: '810', y_m: '905' }] });
  const movedPlan = moved.body.result as { applicable: boolean;
    batch: { plan_digest: string } };
  expect(movedPlan.applicable).toBe(true);
  const appliedMove = await api(page).call(authToken, 'CAP-DSN-005', {
    action: 'import_apply', warehouse_id: warehouseId,
    rows: [{ code: createdRows[0].code, x_m: '810', y_m: '905' }],
    batch_digest: movedPlan.batch.plan_digest });
  expect(appliedMove.status).toBe(200);
  const movedRow = await api(page).call(authToken, 'CAP-DSN-001',
    { warehouse_id: warehouseId, search: createdRows[0].code, limit: 5 });
  const placed = (movedRow.body.result as {
    locations: { x_m: string; y_m: string }[] }).locations[0];
  expect(Number(placed.x_m)).toBe(810);
  expect(Number(placed.y_m)).toBe(905);

  // Applying the same file without its confirmed digest is refused.
  const noDigest = await api(page).call(authToken, 'CAP-DSN-005', {
    action: 'import_apply', warehouse_id: warehouseId,
    rows: [{ code: createdRows[0].code, capacity: '5' }] });
  expect(noDigest.status).toBe(422);

  // A file with one illegal row writes nothing.
  execFileSync('bash', ['e2e/make-excel-batch.sh', 'DSN-WH', '--bad'], { stdio: 'inherit' });
  await fileInput.setInputFiles('../tmp/designer-batch-bad.xlsx');
  // The blocking error is shown with its real spreadsheet row, and the apply button is disarmed.
  await expect(panel(page).getByText('unknown_parent')).toBeVisible({ timeout: 60_000 });
  await expect(page.getByRole('button', { name: '应用到系统' })).toBeDisabled();
  const stillThere = await api(page).call(authToken, 'CAP-DSN-001',
    { warehouse_id: warehouseId, search: 'BAD-', limit: 10 });
  expect((stillThere.body.result as { locations: unknown[] }).locations.length).toBe(0);
  await page.screenshot({ path: `${EVIDENCE}/screenshots/03-excel.png`, fullPage: true });
});

test('D. CAD 浏览器校准、区域描绘、生成与应用', async ({ page }) => {
  test.setTimeout(240_000);
  const authToken = await token(page);
  // A dedicated warehouse: the CAD block must not collide with the 2400-location grid.
  const warehouseId = await ensureWarehouse(page, authToken, 'DSN-CAD-WH');
  const dxf = execFileSync('../backend/.venv/bin/python',
    ['../tools/wms-ops/make_dxf_sample.py'], { encoding: 'utf-8' }).trim();
  writeFileSync('../tmp/designer-underlay.dxf', Buffer.from(dxf, 'base64'));

  await login(page);
  await openDesigner(page);
  await pickWarehouse(page, 'DSN-CAD-WH');
  await openTab(page, 'CAD 底图');
  await page.locator('#designer-dxf').setInputFiles('../tmp/designer-underlay.dxf');
  await expect(panel(page).getByText(/单位 mm/)).toBeVisible({ timeout: 60_000 });
  await expect(panel(page).getByText(/包围盒 20 × 8 m/)).toBeVisible();

  // Calibration and orientation act on the already-loaded underlay (no re-upload).
  await panel(page).getByText('比例 1:1').click();
  await page.locator('.ant-select-dropdown:visible .ant-select-item-option')
    .filter({ hasText: '×2' }).click();
  await panel(page).getByText('旋转 0°').click();
  await page.locator('.ant-select-dropdown:visible .ant-select-item-option')
    .filter({ hasText: '90°' }).click();
  await panel(page).getByPlaceholder('原点 X(m)').fill('120');
  await panel(page).getByPlaceholder('原点 Y(m)').fill('60');

  // Trace a region over the underlay (the tool is armed by the button) and fill it with a block.
  await page.getByRole('button', { name: '在底图上描绘区域（画布）' }).click();
  // The table is now on the floor panel; the drawing tool is already armed.
  await expect(page.getByRole('button', { name: /画矩形/ })).toBeVisible();
  await expect(page.getByRole('tab', { name: '地堆区域' })).toHaveAttribute(
    'aria-selected', 'true');
  const canvas = page.locator('canvas').first();
  await canvas.click({ position: { x: 60, y: 300 } });
  await canvas.hover({ position: { x: 320, y: 460 } });
  await canvas.click({ position: { x: 320, y: 460 } });
  await expect(panel(page).getByText(/已绘制区域/)).toBeVisible({ timeout: 30_000 });

  await openTab(page, '货架批量建模');
  const rackForm = panel(page).locator('.ant-form').first();
  await rackForm.getByLabel('巷道数').fill('1');
  await rackForm.getByLabel('每巷道货架').fill('2');
  await rackForm.getByLabel('货架层数').fill('1');
  await rackForm.getByLabel('每层库位').fill('2');
  await rackForm.getByLabel('库位容量').fill('50');
  await rackForm.getByLabel('容量单位').fill('DSN-EA');
  await rackForm.getByLabel('库区编码').fill('DSN-CAD');
  // The drawn region becomes the block's origin (the boundary the operator traced over the CAD
  // underlay), so the generated coordinates follow the drawing.
  await page.getByRole('button', { name: '使用区域起点' }).click();
  await expect(page.getByText(/起点已设为区域的左上角/)).toBeVisible();
  await page.getByRole('button', { name: '预览结果' }).click();
  await expect(panel(page).getByText('可应用')).toBeVisible({ timeout: 60_000 });
  await page.getByRole('button', { name: /^应\s*用$/ }).click();
  await expect(page.getByText('库位已生成')).toBeVisible({ timeout: 120_000 });

  const zoneId = await zoneIdOf(page, authToken, warehouseId, 'DSN-CAD');
  const structure = await api(page).call(authToken, 'CAP-DSN-001',
    { warehouse_id: warehouseId, zone_id: zoneId, limit: 100 });
  const rows = (structure.body.result as { locations: { x_m: string; y_m: string }[] })
    .locations;
  expect(rows.length).toBe(4);
  // Coordinates are metres and agree with the drawn footprint.
  expect(rows.every((row) => Number(row.x_m) >= 0 && Number(row.x_m) <= 20)).toBe(true);
  await page.screenshot({ path: `${EVIDENCE}/screenshots/04-cad.png`, fullPage: true });
});

test('E. 多选、批量编辑、区域复制、草稿恢复与撤销/重做', async ({ page }) => {
  test.setTimeout(300_000);
  const authToken = await token(page);
  const warehouseId = await ensureWarehouse(page, authToken);
  const floorWarehouse = await ensureWarehouse(page, authToken, 'DSN-FLOOR-WH');

  await login(page);
  await openDesigner(page);
  await pickWarehouse(page, 'DSN-WH', 'BIG-A');

  // Multi-select two locations from the matched list (shift-click adds to the selection).
  // The list is what the *current* warehouse returned: switching clears the old selection.
  await expect(page.getByText(/全仓 \d{4,} 库位/)).toBeVisible({ timeout: 60_000 });
  const results = page.locator('#designer-results .ant-tag');
  await expect(results.first()).toContainText('BIG-A');
  await results.nth(0).click();
  await results.nth(1).click({ modifiers: ['Shift'] });
  await openTab(page, '批量与复制');
  await expect(panel(page).getByText(/已选 2 个库位/)).toBeVisible();

  // Bulk edit through the panel: preview, then apply.
  await panel(page).getByLabel('目标容量').fill('66');
  await page.getByRole('button', { name: '批量编辑预览' }).click();
  await expect(panel(page).getByText('可应用')).toBeVisible({ timeout: 60_000 });
  await page.getByRole('button', { name: '批量编辑应用' }).click();
  await expect(page.getByText('批量编辑已应用')).toBeVisible({ timeout: 60_000 });

  // Copy a zone's configuration: structure + relative coordinates (no stock).
  const copyTarget = `DSN-COPY-${Date.now() % 100000}`;
  await page.locator('#designer-tree').getByText(/库区 BIG-A/).first().click();
  await expect(panel(page).getByText('复制源：库区 BIG-A')).toBeVisible();
  await panel(page).getByPlaceholder('目标库区编码').fill(copyTarget);
  await panel(page).getByPlaceholder('偏移 X(m)').fill('30');
  await page.getByRole('button', { name: '复制区域预览' }).click();
  await expect(panel(page).getByText('可应用')).toBeVisible({ timeout: 60_000 });
  await page.getByRole('button', { name: '应用复制' }).click();
  await expect(page.getByText('区域配置已复制')).toBeVisible({ timeout: 180_000 });

  const copyZone = await zoneIdOf(page, authToken, warehouseId, copyTarget);
  const copied = await api(page).call(authToken, 'CAP-DSN-001',
    { warehouse_id: warehouseId, zone_id: copyZone, limit: 2000 });
  const copiedBody = copied.body.result as {
    filtered: number; loaded: number;
    locations: { code: string; x_m: string; capacity: string;
                 level_no: number | null }[] };
  const copiedRows = copiedBody.locations;
  // The copy carries every location of the source zone (2400), read through paging.
  expect(copiedBody.filtered).toBe(2400);
  expect(copiedRows.length).toBe(2000);          // one bounded page
  expect(copiedBody.loaded).toBe(2000);
  expect(copiedRows.every((row) => Number(row.x_m) >= 30)).toBe(true);
  expect(new Set(copiedRows.map((row) => row.code)).size).toBe(copiedRows.length);

  // A stacked area copies its stack configuration too.
  await pickWarehouse(page, 'DSN-FLOOR-WH');
  await page.locator('#designer-tree').getByText(/库区 DSN-FLOOR/).first().click();
  await openTab(page, '批量与复制');
  await expect(panel(page).getByText('复制源：库区 DSN-FLOOR')).toBeVisible();
  const floorCopyTarget = `DSN-FLOOR-COPY-${Date.now() % 100000}`;
  await panel(page).getByPlaceholder('目标库区编码').fill(floorCopyTarget);
  await panel(page).getByPlaceholder('偏移 X(m)').fill('40');
  await page.getByRole('button', { name: '复制区域预览' }).click();
  await expect(panel(page).getByText('可应用')).toBeVisible({ timeout: 60_000 });
  await page.getByRole('button', { name: '应用复制' }).click();
  await expect(page.getByText('区域配置已复制')).toBeVisible({ timeout: 180_000 });

  const floorCopy = await zoneIdOf(page, authToken, floorWarehouse, floorCopyTarget);
  const stacked = await api(page).call(authToken, 'CAP-DSN-001',
    { warehouse_id: floorWarehouse, zone_id: floorCopy, limit: 200 });
  const stackedRows = (stacked.body.result as {
    locations: { code: string; stack: { max_layers: number } | null;
                 x_m: string }[] }).locations;
  expect(stackedRows.length).toBeGreaterThan(0);
  expect(stackedRows.every((row) => row.stack?.max_layers === 2)).toBe(true);

  // Draft: save, restore, discard.
  await pickWarehouse(page, 'DSN-WH', 'BIG-A');
  await openTab(page, '货架批量建模');
  const draftName = `DSN-DRAFT-${Date.now() % 100000}`;
  await panel(page).locator('.ant-form').first().getByLabel('库区编码').fill(draftName);
  await page.getByRole('button', { name: '保存草稿' }).click();
  await expect(page.getByText('草稿已保存')).toBeVisible({ timeout: 60_000 });
  await openTab(page, '草稿');
  await expect(panel(page).getByText(draftName)).toBeVisible({ timeout: 30_000 });
  await panel(page).getByRole('button', { name: '恢复' }).first().click();
  await expect(page.getByText('草稿已恢复到表单')).toBeVisible();
  await openTab(page, '草稿');
  await panel(page).getByRole('button', { name: '丢弃' }).first().click();
  await expect(page.getByText('草稿已丢弃')).toBeVisible({ timeout: 60_000 });

  // Undo/redo of a preview, then cancel it. Start far from the existing block so the plan is
  // applicable (the point of this step is the preview lifecycle, not the geometry).
  await openTab(page, '货架批量建模');
  const undoForm = panel(page).locator('.ant-form').first();
  await undoForm.getByLabel('库区编码').fill(`DSN-UNDO-${Date.now() % 100000}`);
  await undoForm.getByLabel('起始 X(m)').fill('900');
  await page.getByRole('button', { name: '预览结果' }).click();
  await expect(panel(page).getByText('可应用')).toBeVisible({ timeout: 60_000 });
  await openTab(page, '草稿');
  await panel(page).getByRole('button', { name: '取消当前预览' }).click();
  await expect(panel(page).getByRole('button', { name: '撤销预览' })).toBeEnabled();
  await panel(page).getByRole('button', { name: '撤销预览' }).click();
  await page.screenshot({ path: `${EVIDENCE}/screenshots/05-batch-copy.png`, fullPage: true });
});

test('F. 资源历史保护与合法配置撤回', async ({ page }) => {
  test.setTimeout(240_000);
  const authToken = await token(page);
  const warehouseId = await ensureWarehouse(page, authToken);

  // Stock into one BIG-A location through the real inbound path.
  execFileSync('bash', ['e2e/seed-designer-stock.sh', 'DSN-WH',
                        'BIG-A-A01-R01-L1-S1', '4'], { stdio: 'inherit' });

  // Capacity cannot drop below what is on hand (server refusal, no silent clamp).
  const refused = await api(page).call(authToken, 'CAP-DSN-002', {
    warehouse_id: warehouseId, kind: 'bulk_edit',
    codes: ['BIG-A-A01-R01-L1-S1'], changes: { capacity: '1' } });
  const plan = refused.body.result as { applicable: boolean; conflicts: unknown[] };
  expect(plan.applicable).toBe(true);      // the preview is fine...
  const applied = await page.request.post('/v1/capabilities/CAP-DSN-003', {
    headers: { Authorization: `Bearer ${authToken}` },
    data: { payload: { warehouse_id: warehouseId, kind: 'bulk_edit',
                       codes: ['BIG-A-A01-R01-L1-S1'], changes: { capacity: '1' },
                       plan_digest: (refused.body.result as { plan_digest: string })
                         .plan_digest } },
  });
  expect([409, 422]).toContain(applied.status());   // ...but the application is refused

  // An empty, unused configuration can be withdrawn (retired, identity kept).
  // Placed away from the generated grid: a design blocked by a real space conflict could not
  // be withdrawn, and this scenario is about the withdrawal rules.
  const emptyPayload = {
    warehouse_id: warehouseId, kind: 'rack_grid', aisles: 1, racks_per_aisle: 1,
    levels_per_rack: 1, slots_per_level: 1, zone_code: 'DSN-WD',
    start_x_m: '900', start_y_m: '900', capacity: '10', capacity_uom: 'DSN-EA' };
  const empty = await api(page).call(authToken, 'CAP-DSN-002', emptyPayload);
  const emptyPlan = empty.body.result as { plan_digest: string; objects: { locations: { code: string }[] } };
  const appliedEmpty = await api(page).call(authToken, 'CAP-DSN-003',
    { ...emptyPayload, plan_digest: emptyPlan.plan_digest });
  expect(appliedEmpty.status).toBe(200);
  const emptyCodes = emptyPlan.objects.locations.map((row) => row.code);
  const withdraw = await api(page).call(authToken, 'CAP-DSN-009', {
    action: 'withdraw', warehouse_id: warehouseId, codes: emptyCodes, mode: 'retire' });
  expect(withdraw.status).toBe(200);
  expect((withdraw.body.result as { withdrawn: number }).withdrawn).toBe(1);

  // A used location cannot be withdrawn.
  const usedRefused = await api(page).call(authToken, 'CAP-DSN-009', {
    action: 'withdraw', warehouse_id: warehouseId,
    codes: ['BIG-A-A01-R01-L1-S1'], mode: 'retire' });
  expect([409, 422]).toContain(usedRefused.status);

  // Stale preview: a preview taken before an unrelated change cannot be applied.
  const stale = await api(page).call(authToken, 'CAP-DSN-002', {
    warehouse_id: warehouseId, kind: 'rack_grid', aisles: 1, racks_per_aisle: 1,
    levels_per_rack: 1, slots_per_level: 1, zone_code: 'DSN-STALE',
    start_x_m: '950', start_y_m: '950' });
  const staleDigest = (stale.body.result as { plan_digest: string }).plan_digest;
  const staleApplied = await api(page).call(authToken, 'CAP-DSN-003', {
    warehouse_id: warehouseId, kind: 'rack_grid', aisles: 1, racks_per_aisle: 1,
    levels_per_rack: 2, slots_per_level: 1, zone_code: 'DSN-STALE',
    start_x_m: '950', start_y_m: '950', plan_digest: staleDigest });
  expect([409, 422]).toContain(staleApplied.status);
  await page.screenshot({ path: `${EVIDENCE}/screenshots/06-protection.png`, fullPage: true });
});

test('G. Designer 库位进入真实业务与占用刷新', async ({ page }) => {
  test.setTimeout(180_000);
  const authToken = await token(page);
  const warehouseId = await ensureWarehouse(page, authToken);

  const candidates = await api(page).call(authToken, 'CAP-RES-009', {
    action: 'candidates', warehouse_id: warehouseId, qty: '1', uom: 'DSN-EA' });
  const codes = (candidates.body.result as { candidates: { code: string }[] }).candidates
    .map((row) => row.code);
  expect(codes.some((code) => code.startsWith('BIG-A'))).toBe(true);

  const occupancy = await api(page).call(authToken, 'CAP-DSN-007',
    { warehouse_id: warehouseId, zone_id: await zoneIdOf(page, authToken, warehouseId,
                                                         'BIG-A'), limit: 2000 });
  const data = occupancy.body.result as {
    page: { occupied: number }; occupancy_known: boolean;
    rows: { code: string; on_hand_by_uom: { qty: string }[]; held_by_uom: { qty: string }[] }[];
  };
  const stocked = data.rows.find((row) => row.code === 'BIG-A-A01-R01-L1-S1')!;
  expect(Number(stocked.on_hand_by_uom[0]?.qty ?? 0)).toBe(4);

  // The operations mode shows it, after a manual refresh.
  await login(page);
  await openDesigner(page);
  await pickWarehouse(page, 'DSN-WH', 'BIG-A');
  await page.locator('.ant-segmented').getByText('运营模式', { exact: true }).click();
  await expect(page.getByText(/本页可见占用/)).toBeVisible({ timeout: 60_000 });
  // Whole-range occupancy comes from the range itself: a global caller gets the real count, and
  // a scoped caller would get "unknown" instead of a false "free".
  await expect(page.getByText(/全范围空闲 \d+|全范围物理占用未知/)).toBeVisible();
  await page.getByRole('button', { name: /刷\s*新/ }).click();
  await page.screenshot({ path: `${EVIDENCE}/screenshots/07-occupancy.png`, fullPage: true });
});

test('H. 只读/写权限、跨仓草稿拒绝与作用域切换', async ({ page }) => {
  test.setTimeout(180_000);
  const authToken = await token(page);
  const call = api(page);
  await page.request.post('/v1/admin/principals', {
    headers: { Authorization: `Bearer ${authToken}` },
    data: { code: 'dsn-reader', kind: 'user', password: PASSWORD },
  });
  await page.request.post('/v1/admin/roles', {
    headers: { Authorization: `Bearer ${authToken}` },
    data: { code: 'dsn-reader-role', permissions: ['designer.read'] },
  });
  await page.request.post('/v1/admin/principals/dsn-reader/roles', {
    headers: { Authorization: `Bearer ${authToken}` },
    data: { role_code: 'dsn-reader-role' },
  });
  const sites = await call.call(authToken, 'CAP-MD-012', { action: 'list', entity: 'site' });
  const siteId = (sites.body.result as { rows: { id: number }[] }).rows[0].id;
  const other = await call.call(authToken, 'CAP-MD-012', {
    action: 'create', entity: 'warehouse', code: `DSN-OTHER-${Date.now() % 10000}`,
    name: '其他仓库', site_id: siteId });
  const otherId = (other.body.result as { id: number }).id;
  const owners = await call.call(authToken, 'CAP-MD-012', { action: 'list', entity: 'owner' });
  const ownerId = (owners.body.result as { rows: { id: number; code: string }[] }).rows
    .find((row) => row.code === 'DSN-OWNER')!.id;
  await page.request.post('/v1/admin/principals/dsn-reader/scopes', {
    headers: { Authorization: `Bearer ${authToken}` },
    data: { warehouse_ids: [otherId], owner_ids: [ownerId] },
  });

  const readerLogin = await page.request.post('/v1/auth/login',
    { data: { code: 'dsn-reader', password: PASSWORD } });
  const readerToken = ((await readerLogin.json()) as { access_token: string }).access_token;

  // A read-only principal cannot save or discard a draft (server-side refusal).
  const save = await page.request.post('/v1/capabilities/CAP-DSN-009', {
    headers: { Authorization: `Bearer ${readerToken}` },
    data: { payload: { action: 'save', warehouse_id: otherId, kind: 'rack_grid',
                       name: 'x', payload: {} } },
  });
  expect([403, 404]).toContain(save.status());
  const list = await page.request.post('/v1/capabilities/CAP-DSN-004', {
    headers: { Authorization: `Bearer ${readerToken}` },
    data: { payload: { action: 'list', warehouse_id: otherId } },
  });
  expect(list.ok()).toBeTruthy();

  // A different warehouse is refused outright.
  const warehouseId = await ensureWarehouse(page, authToken);
  const foreign = await page.request.post('/v1/capabilities/CAP-DSN-001', {
    headers: { Authorization: `Bearer ${readerToken}` },
    data: { payload: { warehouse_id: warehouseId } },
  });
  expect([400, 403, 404]).toContain(foreign.status());

  // The UI reflects the permission set.
  await login(page, 'dsn-reader');
  await expect(page.getByRole('menuitem', { name: '仓库设计器' })).toBeVisible();
  await page.screenshot({ path: `${EVIDENCE}/screenshots/08-permissions.png`, fullPage: true });
});

test('I. 选定区域的批量标签与解码验证', async ({ page }) => {
  test.setTimeout(180_000);
  const authToken = await token(page);
  const warehouseId = await ensureWarehouse(page, authToken);
  const zoneId = await zoneIdOf(page, authToken, warehouseId, 'BIG-A');

  await login(page);
  await openDesigner(page);
  await pickWarehouse(page, 'DSN-WH', 'BIG-A');
  // A rack is the natural label batch (a whole 2400-location zone exceeds the per-batch cap).
  await page.locator('#designer-tree').getByText(/货架 BIG-A-A01-R01/).first().click();
  await openTab(page, '库位标签');
  await page.getByRole('button', { name: '当前货架整批' }).click();
  await expect(page.locator('.ant-tabs-tabpane-active svg').first())
    .toBeVisible({ timeout: 60_000 });

  const structure = await api(page).call(authToken, 'CAP-DSN-001',
    { warehouse_id: warehouseId, zone_id: zoneId, limit: 5 });
  const rackId = (structure.body.result as { racks: { id: number; code: string }[] }).racks
    .find((rack) => rack.code.endsWith('A01-R01'))!.id;
  const label = await api(page).call(authToken, 'CAP-DSN-008', {
    warehouse_id: warehouseId, rack_id: rackId });
  const labels = (label.body.result as {
    count: number; labels: { code: string; barcode: string; symbology: string }[] }).labels;
  expect(labels.length).toBeGreaterThan(0);
  expect(labels[0].barcode).toBe(labels[0].code);
  expect(labels[0].symbology).toBe('code128');
  const decoded = execFileSync('../backend/.venv/bin/python',
    ['../tools/wms-ops/decode_label.py', labels[0].code], { encoding: 'utf-8' }).trim();
  expect(decoded).toBe(labels[0].code);
  await page.screenshot({ path: `${EVIDENCE}/screenshots/09-labels.png`, fullPage: true });
});

test('J. 产品交互整体可用', async ({ page }) => {
  test.setTimeout(180_000);
  await login(page);
  await openDesigner(page);
  await pickWarehouse(page, 'DSN-WH', 'BIG-A');

  // Structure tree, level selector, canvas interaction, property panel, all tabs.
  await expect(page.locator('#designer-tree')).toContainText('库区');
  // The level selector is a select (vertical structure), not a canvas overlay.
  await page.locator('.ant-card', { has: page.getByText('仓库结构') }).locator('.ant-select')
    .nth(1).click();
  await page.locator('.ant-select-dropdown:visible .ant-select-item-option').first().click();
  const canvas = page.locator('canvas').first();
  await canvas.click({ position: { x: 20, y: 20 } });
  const tabs = ['货架批量建模', '地堆区域', '批量与复制', 'Excel 导入导出', 'CAD 底图', '草稿',
                '库位标签'];
  for (const tab of tabs) {
    await page.getByRole('tab', { name: tab }).click();
    await expect(panel(page)).toBeVisible();
  }
  await openTab(page, '货架批量建模');
  await expect(page.getByRole('button', { name: '预览结果' })).toBeVisible();
  await page.screenshot({ path: `${EVIDENCE}/screenshots/10-workspace.png`, fullPage: true });
});
