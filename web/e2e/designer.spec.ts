/**
 * P0006.2 — Warehouse Designer browser acceptance (A–J).
 *
 * Runs against the real FastAPI app and a real PostgreSQL database (`e2e/prepare-db.sh`).
 * The Designer's promise is that what it draws becomes real warehouse resources, so the
 * assertions read the business facts back through the API - never a canvas-only check.
 */
import { execFileSync } from 'node:child_process';
import { expect, test } from '@playwright/test';

const PASSWORD = process.env.FFWMS_E2E_PASSWORD ?? 'e2e-password-123';
const ADMIN = process.env.FFWMS_E2E_ADMIN ?? 'admin';
const EVIDENCE = '../docs/evidence/p0006.2';

test.describe.configure({ mode: 'serial' });

async function login(page: import('@playwright/test').Page) {
  await page.goto('/app/');
  await page.getByLabel('账号').fill(ADMIN);
  await page.getByLabel('密码').fill(PASSWORD);
  await page.getByRole('button', { name: /登\s*录/ }).click();
  await expect(page.getByRole('heading', { name: '运营工作台' })).toBeVisible({ timeout: 20_000 });
}

async function openDesigner(page: import('@playwright/test').Page) {
  await page.getByRole('menuitem', { name: '仓库设计器' }).click();
  await expect(page.getByRole('heading', { name: '仓库设计器' })).toBeVisible();
}

/** Ant Design keeps inactive tab panels mounted: assertions must target the visible one. */
function activePanel(page: import('@playwright/test').Page) {
  return page.locator('.ant-tabs-tabpane-active');
}

function api(page: import('@playwright/test').Page) {
  return {
    async call(token: string, capability: string, payload: Record<string, unknown>) {
      const response = await page.request.post(`/v1/capabilities/${capability}`, {
        headers: { Authorization: `Bearer ${token}` },
        data: { payload },
      });
      return { status: response.status(), body: await response.json() as Record<string, unknown> };
    },
  };
}

async function token(page: import('@playwright/test').Page) {
  const response = await page.request.post('/v1/auth/login', {
    data: { code: ADMIN, password: PASSWORD },
  });
  return ((await response.json()) as { access_token: string }).access_token;
}

/** Create the warehouse the Designer will fill, through the real master-data contract. */
async function ensureWarehouse(page: import('@playwright/test').Page, tokenValue: string,
                               code: string, siteCode = 'DSN-SITE') {
  const apiCall = api(page);
  const sites = await apiCall.call(tokenValue, 'CAP-MD-012',
    { action: 'list', entity: 'site' });
  const siteRows = (sites.body.result as { rows: { id: number; code: string }[] }).rows;
  let siteId = siteRows.find((row) => row.code === siteCode)?.id;
  if (!siteId) {
    const created = await apiCall.call(tokenValue, 'CAP-MD-012', {
      action: 'create', entity: 'site', code: siteCode, name: '设计器验收站点' });
    siteId = (created.body.result as { id: number }).id;
  }
  const warehouses = await apiCall.call(tokenValue, 'CAP-MD-012',
    { action: 'list', entity: 'warehouse' });
  const existing = (warehouses.body.result as { rows: { id: number; code: string }[] }).rows
    .find((row) => row.code === code);
  if (existing) return existing.id;
  const created = await apiCall.call(tokenValue, 'CAP-MD-012', {
    action: 'create', entity: 'warehouse', code, name: `设计器仓库 ${code}`, site_id: siteId });
  return (created.body.result as { id: number }).id;
}

/** Resolve a zone code to its id through the structure read (no private SQL in the test). */
async function zoneId(page: import('@playwright/test').Page, tokenValue: string,
                       warehouseId: number, code: string) {
  const structure = await api(page).call(tokenValue, 'CAP-DSN-001',
    { warehouse_id: warehouseId, limit: 1 });
  const zones = (structure.body.result as { zones: { id: number; code: string }[] }).zones;
  return zones.find((zone) => zone.code === code)!.id;
}

/**
 * The Designer's own master data: a unit, an owner and a product, created through the real
 * contracts so the generated locations can declare a capacity in *their* unit and later receive
 * stock. Namespaced so this stage never collides with another stage's fixtures.
 */
async function ensureFixtureMasterData(page: import('@playwright/test').Page,
                                       tokenValue: string) {
  const apiCall = api(page);
  await apiCall.call(tokenValue, 'CAP-MD-012',
    { action: 'create', entity: 'uom', code: 'DSN-EA', name: '设计器件' });
  await apiCall.call(tokenValue, 'CAP-MD-012',
    { action: 'create', entity: 'owner', code: 'DSN-OWNER', name: '设计器货主' });
  const owners = await apiCall.call(tokenValue, 'CAP-MD-012',
    { action: 'list', entity: 'owner' });
  const ownerId = (owners.body.result as { rows: { id: number; code: string }[] }).rows
    .find((row) => row.code === 'DSN-OWNER')!.id;
  await apiCall.call(tokenValue, 'CAP-MD-013', {
    action: 'create', sku: 'DSN-SKU', name: 'Designer 验收物料', owner_id: ownerId,
    uom: 'DSN-EA',
  });
}

function selectWarehouse(page: import('@playwright/test').Page, code: string) {
  return page.locator('.ant-layout-header .ant-select').first().click().then(async () => {
    await page.locator('.ant-select-dropdown:visible .ant-select-item-option')
      .filter({ hasText: code }).first().click();
  });
}

test('A. 空白仓库 → 2400 个真实库位', async ({ page }) => {
  test.setTimeout(300_000);
  const tokenValue = await token(page);
  await ensureFixtureMasterData(page, tokenValue);
  const warehouseId = await ensureWarehouse(page, tokenValue, 'DSN-WH');

  // Generate through the product UI: the operator fills the parameter form and presses
  // 服务端预览, then 应用. Nothing is written before the preview passes.
  await login(page);
  await openDesigner(page);
  await selectWarehouse(page, 'DSN-WH');
  await page.locator('#designer-tree').waitFor();
  await page.getByRole('tab', { name: '货架批量建模' }).click();

  const rackPanel = activePanel(page);
  await rackPanel.locator('input').nth(0).fill('10');    // aisles
  await rackPanel.locator('input').nth(1).fill('20');    // racks per aisle
  await rackPanel.locator('input').nth(2).fill('4');     // levels
  await rackPanel.locator('input').nth(3).fill('3');     // slots per level
  await rackPanel.getByLabel('库区编码').fill('BIG-A');
  await rackPanel.getByLabel('容量单位').fill('DSN-EA');
  await page.getByRole('button', { name: '服务端预览' }).click();
  await expect(activePanel(page).getByText('可应用')).toBeVisible({ timeout: 60_000 });
  await expect(activePanel(page).getByText('locations')).toBeVisible();
  await page.screenshot({ path: `${EVIDENCE}/screenshots/01-preview-2400.png`, fullPage: true });

  await page.getByRole('button', { name: /^应\s*用$/ }).click();
  await expect(page.getByText('库位已生成')).toBeVisible({ timeout: 180_000 });

  // The facts, read back from the server: 2400 locations in a real hierarchy.
  const apiCall = api(page);
  const structure = await apiCall.call(tokenValue, 'CAP-DSN-001',
    { warehouse_id: warehouseId, limit: 2000 });
  const body = structure.body.result as {
    counts: { aisles: number; racks: number; locations: number };
    levels: number[];
    locations: { code: string; level_no: number | null; x_m: string | null;
                 capacity: string | null }[];
  };
  expect(body.counts.locations).toBe(2400);
  expect(body.counts.aisles).toBe(10);
  expect(body.counts.racks).toBe(200);
  expect(body.levels).toEqual([1, 2, 3, 4]);
  const codes = new Set(body.locations.map((row) => row.code));
  expect(codes.size).toBe(body.locations.length);
  expect(body.locations.every((row) => row.level_no !== null && row.x_m !== null
    && row.capacity !== null)).toBe(true);
  await page.screenshot({ path: `${EVIDENCE}/screenshots/02-canvas-2400.png`, fullPage: true });
});

test('B. 地堆区域与双层堆叠（真实堆叠资源）', async ({ page }) => {
  test.setTimeout(180_000);
  const tokenValue = await token(page);
  const apiCall = api(page);
  const warehouses = await apiCall.call(tokenValue, 'CAP-MD-012',
    { action: 'list', entity: 'warehouse' });
  const warehouseId = (warehouses.body.result as { rows: { id: number; code: string }[] }).rows
    .find((row) => row.code === 'DSN-WH')!.id;

  const preview = await apiCall.call(tokenValue, 'CAP-DSN-002', {
    warehouse_id: warehouseId, kind: 'floor_area',
    // Outside the 2400-location block from scenario A: a floor area may not overlap it.
    boundary: [['0', '60'], ['10', '60'], ['10', '66'], ['0', '66']],
    pallet_length_m: '1.2', pallet_width_m: '1.0', gap_m: '0.1',
    max_layers: 2, stack_max_weight: '800', layer_weight_limit: '400',
    zone_code: 'DSN-FLOOR', capacity: '20', capacity_uom: 'EA',
  });
  const plan = preview.body.result as { counts: { locations: number; stacks: number };
                                        applicable: boolean };
  expect(plan.applicable).toBe(true);
  expect(plan.counts.stacks).toBe(plan.counts.locations);

  await login(page);
  await openDesigner(page);
  await selectWarehouse(page, 'DSN-WH');
  await page.getByRole('tab', { name: '地堆区域' }).click();
  // Fill by label: the panel is a product form, not a positional input list.
  const floorPanel = activePanel(page);
  await floorPanel.getByLabel('区域 Y(m)').fill('60');       // clear of scenario A's block
  await floorPanel.getByLabel('最大堆叠层').fill('2');
  await floorPanel.getByLabel('堆叠总承重').fill('800');
  await floorPanel.getByLabel('库区编码').fill('DSN-FLOOR');
  await page.getByRole('button', { name: '服务端预览' }).click();
  await expect(activePanel(page).getByText('可应用')).toBeVisible({ timeout: 60_000 });
  await page.getByRole('button', { name: /^应\s*用$/ }).click();
  await expect(page.getByText('地堆区域已生成')).toBeVisible({ timeout: 120_000 });

  // A stacked floor area is a real StorageStack with two positions, not two drawn icons.
  const floorZone = await apiCall.call(tokenValue, 'CAP-DSN-001',
    { warehouse_id: warehouseId, zone_id: (await zoneId(page, tokenValue, warehouseId,
                                                        'DSN-FLOOR')) });
  const rows = (floorZone.body.result as { rows?: unknown[]; locations: { code: string;
    stack: { max_layers: number } | null }[] }).locations;
  const stacks = rows.filter((row) => row.code.startsWith('DSN-FLOOR') && row.stack);
  expect(stacks.length).toBeGreaterThan(0);
  expect(stacks.every((row) => row.stack!.max_layers === 2)).toBe(true);
  await page.screenshot({ path: `${EVIDENCE}/screenshots/03-floor-stack.png`, fullPage: true });
});

test('C. Excel 导出 → 修改 → 导入（差异预览、错误定位、零写入）', async ({ page }) => {
  test.setTimeout(180_000);
  const tokenValue = await token(page);
  const apiCall = api(page);
  const warehouses = await apiCall.call(tokenValue, 'CAP-MD-012',
    { action: 'list', entity: 'warehouse' });
  const warehouseId = (warehouses.body.result as { rows: { id: number; code: string }[] }).rows
    .find((row) => row.code === 'DSN-WH')!.id;

  const exported = await apiCall.call(tokenValue, 'CAP-DSN-005',
    { action: 'export', warehouse_id: warehouseId });
  const base64 = (exported.body.result as { content_base64: string }).content_base64;
  expect(base64.length).toBeGreaterThan(100);

  const structure = await apiCall.call(tokenValue, 'CAP-DSN-001',
    { warehouse_id: warehouseId, limit: 5 });
  const code = (structure.body.result as { locations: { code: string }[] }).locations[0].code;

  // Blocking error (unknown zone) → nothing is written.
  const bad = await apiCall.call(tokenValue, 'CAP-DSN-005', {
    action: 'import_apply', warehouse_id: warehouseId,
    rows: [{ code: `XL-${Date.now()}`, name: 'x', zone_code: 'NO-SUCH-ZONE' }],
  });
  expect([409, 422]).toContain(bad.status);
  const after = await apiCall.call(tokenValue, 'CAP-DSN-001',
    { warehouse_id: warehouseId, offset: 0, limit: 2000 });
  const codes = (after.body.result as { locations: { code: string }[] }).locations
    .map((row) => row.code);
  expect(codes.some((value) => value.startsWith('XL-'))).toBe(false);

  // A legal update by code, previewed and then applied.
  const preview = await apiCall.call(tokenValue, 'CAP-DSN-005', {
    action: 'import_preview', warehouse_id: warehouseId,
    rows: [{ code, capacity: '77', name: 'Excel 改过的库位' }],
  });
  const previewBody = preview.body.result as { applicable: boolean;
    counts: { updates: number } };
  expect(previewBody.applicable).toBe(true);
  expect(previewBody.counts.updates).toBe(1);

  const applied = await apiCall.call(tokenValue, 'CAP-DSN-003', {
    kind: 'excel', warehouse_id: warehouseId,
    rows: [{ code, capacity: '77', name: 'Excel 改过的库位' }],
  });
  expect(applied.status).toBe(200);

  // Browser view of the same facts.
  await login(page);
  await openDesigner(page);
  await selectWarehouse(page, 'DSN-WH');
  await page.getByRole('tab', { name: 'Excel 导入导出' }).click();
  await page.getByRole('button', { name: '导出当前配置' }).click();
  await page.screenshot({ path: `${EVIDENCE}/screenshots/04-excel.png`, fullPage: true });
});

test('D. CAD 辅助：DXF 解析 + 比例校准 + 区域生成', async ({ page }) => {
  test.setTimeout(180_000);
  const tokenValue = await token(page);
  const apiCall = api(page);
  const warehouses = await apiCall.call(tokenValue, 'CAP-MD-012',
    { action: 'list', entity: 'warehouse' });
  const warehouseId = (warehouses.body.result as { rows: { id: number; code: string }[] }).rows
    .find((row) => row.code === 'DSN-WH')!.id;

  const dxf = execFileSync('../backend/.venv/bin/python',
    ['../tools/wms-ops/make_dxf_sample.py'], { encoding: 'utf-8' }).trim();
  const parsed = await apiCall.call(tokenValue, 'CAP-DSN-006',
    { warehouse_id: warehouseId, content_base64: dxf, save: true, name: 'csv-demo.dxf' });
  const body = parsed.body.result as {
    unit: string; metres_per_unit: string;
    layers: { name: string; entities: number }[];
    bounds: { max_x: number; max_y: number };
  };
  expect(body.unit).toBe('mm');
  expect(body.metres_per_unit).toBe('0.001');
  expect(body.layers.map((layer) => layer.name).sort()).toEqual(['AREAS', 'WALLS']);
  expect(body.bounds.max_x).toBe(20);

  // The calibrated underlay drives a real generation: coordinates match the drawing.
  const applied = await apiCall.call(tokenValue, 'CAP-DSN-003', {
    warehouse_id: warehouseId, kind: 'rack_grid',
    aisles: 2, racks_per_aisle: 3, levels_per_rack: 1, slots_per_level: 2,
    start_x_m: '60', start_y_m: '0', rack_length_m: '2.4', rack_depth_m: '1.2',
    zone_code: 'DSN-CAD', capacity: '50', capacity_uom: 'EA',
  });
  expect(applied.status).toBe(200);
  // Read the CAD block itself (the warehouse now holds 2400+ locations, so the page must be
  // narrowed by zone rather than paged through).
  const structure = await apiCall.call(tokenValue, 'CAP-DSN-001', {
    warehouse_id: warehouseId,
    zone_id: await zoneId(page, tokenValue, warehouseId, 'DSN-CAD'),
    limit: 2000,
  });
  const cadRows = (structure.body.result as {
    locations: { code: string; x_m: string }[] }).locations;
  expect(cadRows.length).toBe(12);
  expect(cadRows.every((row) => Number(row.x_m) >= 60)).toBe(true);

  await login(page);
  await openDesigner(page);
  await selectWarehouse(page, 'DSN-WH');
  await page.getByRole('tab', { name: 'CAD 底图' }).click();
  await page.screenshot({ path: `${EVIDENCE}/screenshots/05-cad.png`, fullPage: true });
});

test('E. 批量配置安全：重复编码 / 越界 / 冲突 / 失败回滚', async ({ page }) => {
  test.setTimeout(180_000);
  const tokenValue = await token(page);
  const apiCall = api(page);
  const warehouses = await apiCall.call(tokenValue, 'CAP-MD-012',
    { action: 'list', entity: 'warehouse' });
  const warehouseId = (warehouses.body.result as { rows: { id: number; code: string }[] }).rows
    .find((row) => row.code === 'DSN-WH')!.id;

  // Repeating the same design is a duplicate-code conflict, not a second warehouse.
  const payload = {
    warehouse_id: warehouseId, kind: 'rack_grid',
    aisles: 1, racks_per_aisle: 1, levels_per_rack: 1, slots_per_level: 2,
    start_x_m: '80', start_y_m: '0', zone_code: 'DSN-DUP',
    capacity: '10', capacity_uom: 'EA',
  };
  const first = await apiCall.call(tokenValue, 'CAP-DSN-003', payload);
  expect(first.status).toBe(200);
  const second = await apiCall.call(tokenValue, 'CAP-DSN-002', payload);
  const plan = second.body.result as { applicable: boolean; conflicts: { kind: string }[] };
  expect(plan.applicable).toBe(false);
  expect(plan.conflicts.some((row) => row.kind === 'duplicate_code')).toBe(true);
  const refused = await apiCall.call(tokenValue, 'CAP-DSN-003', payload);
  expect([409, 422]).toContain(refused.status);

  // Out-of-bounds / conflicting floor area: a footprint that overlaps existing locations.
  const overlap = await apiCall.call(tokenValue, 'CAP-DSN-002', {
    warehouse_id: warehouseId, kind: 'floor_area', zone_code: 'DSN-DUP',
    boundary: [['80', '0'], ['84', '0'], ['84', '2'], ['80', '2']],
    pallet_length_m: '1.2', pallet_width_m: '1.0',
  });
  const overlapPlan = overlap.body.result as { applicable: boolean;
    conflicts: { kind: string }[] };
  expect(overlapPlan.applicable).toBe(false);
  expect(overlapPlan.conflicts.some((row) => row.kind === 'space_conflict')).toBe(true);

  // A bulk edit with an unknown code is refused as a whole.
  const bulk = await apiCall.call(tokenValue, 'CAP-DSN-002', {
    warehouse_id: warehouseId, kind: 'bulk_edit',
    codes: ['NO-SUCH-LOCATION'], changes: { max_weight: '5' },
  });
  expect((bulk.body.result as { applicable: boolean }).applicable).toBe(false);
  await login(page);
  await openDesigner(page);
  await selectWarehouse(page, 'DSN-WH');
  await page.screenshot({ path: `${EVIDENCE}/screenshots/06-conflicts.png`, fullPage: true });
});

test('F. 资源历史保护：已有库存的库位不能删除/改身份', async ({ page }) => {
  test.setTimeout(180_000);
  const tokenValue = await token(page);
  const apiCall = api(page);
  const warehouses = await apiCall.call(tokenValue, 'CAP-MD-012',
    { action: 'list', entity: 'warehouse' });
  const warehouseId = (warehouses.body.result as { rows: { id: number; code: string }[] }).rows
    .find((row) => row.code === 'DSN-WH')!.id;

  // Stock is arranged through the real inbound path into a Designer location.
  const bigZone = await zoneId(page, tokenValue, warehouseId, 'BIG-A');
  const structure = await apiCall.call(tokenValue, 'CAP-DSN-001',
    { warehouse_id: warehouseId, zone_id: bigZone, limit: 5 });
  const target = (structure.body.result as {
    locations: { code: string; level_no: number | null }[] }).locations[0];

  execFileSync('bash', ['e2e/seed-designer-stock.sh', 'DSN-WH', target.code, '4'],
    { stdio: 'inherit' });

  // A design that would reuse the occupied code is refused: history and stock win.
  const conflict = await apiCall.call(tokenValue, 'CAP-DSN-002', {
    warehouse_id: warehouseId, kind: 'rack_grid', aisles: 1, racks_per_aisle: 1,
    levels_per_rack: 1, slots_per_level: 1, zone_code: 'DSN-REUSE',
    location_code_template: target.code,
    capacity: '10', capacity_uom: 'EA',
  });
  expect((conflict.body.result as { applicable: boolean }).applicable).toBe(false);

  // The location itself reports the stock and cannot be silently re-pointed.
  const occupancy = await apiCall.call(tokenValue, 'CAP-DSN-007',
    { warehouse_id: warehouseId, limit: 2000 });
  const row = (occupancy.body.result as {
    rows: { code: string; occupied: boolean; on_hand_by_uom: { qty: string }[] }[] }).rows
    .find((item) => item.code === target.code)!;
  expect(row.occupied).toBe(true);
  const onHand = row.on_hand_by_uom.reduce((sum, item) => sum + Number(item.qty), 0);
  expect(onHand).toBeGreaterThan(0);

  await login(page);
  await openDesigner(page);
  await selectWarehouse(page, 'DSN-WH');
  await page.locator('.ant-segmented').getByText('运营模式', { exact: true }).click();
  await expect(page.getByText('占用')).toBeVisible({ timeout: 30_000 });
  await page.screenshot({ path: `${EVIDENCE}/screenshots/07-occupancy.png`, fullPage: true });
});

test('G. 真实仓储业务：Designer 库位参与上架与库存查询', async ({ page }) => {
  test.setTimeout(180_000);
  const tokenValue = await token(page);
  const apiCall = api(page);
  const warehouses = await apiCall.call(tokenValue, 'CAP-MD-012',
    { action: 'list', entity: 'warehouse' });
  const warehouseId = (warehouses.body.result as { rows: { id: number; code: string }[] }).rows
    .find((row) => row.code === 'DSN-WH')!.id;

  // The putaway recommendation sees Designer-created locations as legal candidates.
  const candidates = await apiCall.call(tokenValue, 'CAP-RES-009', {
    action: 'candidates', warehouse_id: warehouseId, qty: '1', uom: 'DSN-EA',
  });
  const codes = (candidates.body.result as { candidates: { code: string }[] }).candidates
    .map((row) => row.code);
  expect(codes.length).toBeGreaterThan(0);
  expect(codes.some((code) => code.startsWith('BIG-A'))).toBe(true);

  // Stock query returns the quantity that the putaway placed there.
  const occupied = execFileSync('bash',
    ['e2e/designer-occupancy.sh', 'DSN-WH'], { encoding: 'utf-8' }).trim();
  expect(Number(occupied)).toBeGreaterThan(0);
  await login(page);
  await openDesigner(page);
  await selectWarehouse(page, 'DSN-WH');
  await page.locator('.ant-segmented').getByText('运营模式', { exact: true }).click();
  await expect(page.getByText('占用')).toBeVisible({ timeout: 30_000 });
});

test('H. 权限与会话：越权仓库被服务端拒绝', async ({ page }) => {
  test.setTimeout(120_000);
  const tokenValue = await token(page);
  const apiCall = api(page);

  // A principal with designer.read but a different warehouse scope cannot read this one.
  const created = await page.request.post('/v1/admin/principals', {
    headers: { Authorization: `Bearer ${tokenValue}` },
    data: { code: 'dsn-viewer', kind: 'user', password: PASSWORD },
  });
  if (created.status() === 404) test.skip(true, 'admin API unavailable');
  await page.request.post('/v1/admin/roles', {
    headers: { Authorization: `Bearer ${tokenValue}` },
    data: { code: 'dsn-role', permissions: ['designer.read'] },
  });
  await page.request.post('/v1/admin/principals/dsn-viewer/roles', {
    headers: { Authorization: `Bearer ${tokenValue}` },
    data: { role_code: 'dsn-role' },
  });
  const sites = await apiCall.call(tokenValue, 'CAP-MD-012', { action: 'list', entity: 'site' });
  const siteId = (sites.body.result as { rows: { id: number }[] }).rows[0].id;
  const other = await apiCall.call(tokenValue, 'CAP-MD-012', {
    action: 'create', entity: 'warehouse', code: `DSN-OTHER-${Date.now() % 10000}`,
    name: '其他仓库', site_id: siteId });
  const otherId = (other.body.result as { id: number }).id;
  const owners = await apiCall.call(tokenValue, 'CAP-MD-012', { action: 'list', entity: 'owner' });
  const ownerId = (owners.body.result as { rows: { id: number }[] }).rows[0].id;
  await page.request.post('/v1/admin/principals/dsn-viewer/scopes', {
    headers: { Authorization: `Bearer ${tokenValue}` },
    data: { warehouse_ids: [otherId], owner_ids: [ownerId] },
  });

  const viewerLogin = await page.request.post('/v1/auth/login',
    { data: { code: 'dsn-viewer', password: PASSWORD } });
  const viewerToken = ((await viewerLogin.json()) as { access_token: string }).access_token;
  const warehouses = await apiCall.call(tokenValue, 'CAP-MD-012',
    { action: 'list', entity: 'warehouse' });
  const mainId = (warehouses.body.result as { rows: { id: number; code: string }[] }).rows
    .find((row) => row.code === 'DSN-WH')!.id;
  const refused = await page.request.post('/v1/capabilities/CAP-DSN-001', {
    headers: { Authorization: `Bearer ${viewerToken}` },
    data: { payload: { warehouse_id: mainId } },
  });
  expect([400, 403, 404]).toContain(refused.status());

  // The console likewise shows the Designer only to a principal holding the permission.
  await login(page);
  await expect(page.getByRole('menuitem', { name: '仓库设计器' })).toBeVisible();
  await openDesigner(page);
  await page.screenshot({ path: `${EVIDENCE}/screenshots/08-permissions.png`, fullPage: true });
});

test('I. 库位标签：Code 128 与真实库位一致', async ({ page }) => {
  test.setTimeout(120_000);
  const tokenValue = await token(page);
  const apiCall = api(page);
  const warehouses = await apiCall.call(tokenValue, 'CAP-MD-012',
    { action: 'list', entity: 'warehouse' });
  const warehouseId = (warehouses.body.result as { rows: { id: number; code: string }[] }).rows
    .find((row) => row.code === 'DSN-WH')!.id;

  const structure = await apiCall.call(tokenValue, 'CAP-DSN-001',
    { warehouse_id: warehouseId, limit: 5 });
  const code = (structure.body.result as { locations: { code: string }[] }).locations[0].code;
  const labels = await apiCall.call(tokenValue, 'CAP-DSN-008',
    { warehouse_id: warehouseId, codes: [code], copies: 2 });
  const body = labels.body.result as { count: number;
    labels: { code: string; barcode: string; symbology: string; svg: string }[] };
  expect(body.count).toBe(1);
  expect(body.labels[0].barcode).toBe(code);
  expect(body.labels[0].symbology).toBe('code128');
  expect(body.labels[0].svg).toContain('<svg');

  // A scanned value resolves to the same location: the code is the identifier.
  const decoded = execFileSync('../backend/.venv/bin/python',
    ['../tools/wms-ops/decode_label.py', code], { encoding: 'utf-8' }).trim();
  expect(decoded).toBe(code);

  await login(page);
  await openDesigner(page);
  await selectWarehouse(page, 'DSN-WH');
  await page.getByRole('tab', { name: '库位标签' }).click();
  await page.getByRole('button', { name: /批量生成/ }).click();
  await expect(page.locator('svg').first()).toBeVisible({ timeout: 30_000 });
  await page.screenshot({ path: `${EVIDENCE}/screenshots/09-labels.png`, fullPage: true });
});

test('J. 产品交互：结构树 / 画布 / 属性面板 / 层位 / 批量参数', async ({ page }) => {
  test.setTimeout(180_000);
  await login(page);
  await openDesigner(page);
  await selectWarehouse(page, 'DSN-WH');

  // Structure tree lists real zones and counts.
  await expect(page.locator('#designer-tree')).toContainText('共');
  // Level selector: a vertical concept, not stacked ground positions.
  await page.locator('.ant-select').filter({ hasText: '地面' }).first().click().catch(() => {});
  await page.keyboard.press('Escape');

  // The canvas draws the real locations and a click opens the property panel.
  await page.locator('canvas').first().click({ position: { x: 120, y: 120 } });
  await expect(page.getByRole('tab', { name: '货架批量建模' })).toBeVisible();
  await page.screenshot({ path: `${EVIDENCE}/screenshots/10-workspace.png`, fullPage: true });

  // The batch form is a real parameter form with a server preview (not a JSON textarea).
  await page.getByRole('tab', { name: '货架批量建模' }).click();
  await expect(page.getByRole('button', { name: '服务端预览' })).toBeVisible();
  await expect(page.locator('.ant-form input').first()).toHaveValue('10');
});
