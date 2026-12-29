/**
 * Shared browser-acceptance helpers (P0006.3).
 *
 * Each scenario file imports these; a scenario never depends on another scenario having run, so a
 * blocker in one flow cannot hide or fake another. Environment set-up goes through the same
 * capability API the console uses; every business step under test happens in the browser.
 */
import { execFileSync } from 'node:child_process';
import { expect } from '@playwright/test';
import type { Locator, Page } from '@playwright/test';

export const PASSWORD = process.env.FFWMS_E2E_PASSWORD ?? 'e2e-password-123';
export const ADMIN = process.env.FFWMS_E2E_ADMIN ?? 'admin';
export const APPROVER = process.env.FFWMS_E2E_APPROVER ?? 'approver';

export async function login(page: Page, code = ADMIN) {
  await page.goto('/app/');
  const account = page.getByLabel('账号');
  const password = page.getByLabel('密码');
  await expect(account).toBeVisible({ timeout: 20_000 });
  // A sign-out re-renders the form; typing into it before that settles leaves the field empty,
  // so the value is asserted and re-entered rather than assumed.
  for (let attempt = 0; attempt < 3; attempt += 1) {
    await account.fill(code);
    await password.fill(PASSWORD);
    if (await account.inputValue() === code && await password.inputValue() === PASSWORD) break;
    await page.waitForTimeout(300);
  }
  await page.getByRole('button', { name: /登\s*录/ }).click();
  await expect(page.getByRole('heading', { name: '运营工作台' })).toBeVisible({ timeout: 20_000 });
}

/**
 * Sign out (whoever is signed in) and sign in as `code`.
 *
 * `relogin` above assumes the same account comes back; a scenario that hands the work to another
 * post needs to leave the current session first.
 */
export async function switchUser(page: Page, code: string) {
  await page.goto('/app/');
  const trigger = page.locator('.ant-layout-header .ant-dropdown-trigger').first();
  await expect(trigger).toBeVisible({ timeout: 20_000 });
  await trigger.click();
  await page.getByText(/退\s*出\s*登\s*录/).first().click();
  await expect(page.getByLabel('账号')).toBeVisible({ timeout: 20_000 });
  await login(page, code);
}

/** Sign out and in again: scope lists come from the sign-in response. */
export async function relogin(page: Page, code = ADMIN) {
  await page.goto('/app/');
  await page.locator('.ant-layout-header').getByRole('button', { name: new RegExp(code) }).click();
  await page.getByText(/退\s*出\s*登\s*录/).click();
  await login(page, code);
}

export async function token(page: Page): Promise<string> {
  return page.evaluate(() => sessionStorage.getItem('ffwms.token')
    ?? localStorage.getItem('ffwms.token') ?? '');
}

export interface ApiResult { status: number; body: Record<string, unknown> }

export function api(page: Page) {
  return {
    async call(auth: string, capabilityId: string, payload: Record<string, unknown>,
               extra: Record<string, unknown> = {}): Promise<ApiResult> {
      return page.evaluate(async ({ auth, capabilityId, payload, extra }) => {
        const response = await fetch(`/v1/capabilities/${capabilityId}`, {
          method: 'POST',
          headers: { 'content-type': 'application/json', authorization: `Bearer ${auth}` },
          body: JSON.stringify({ payload, ...extra }),
        });
        return { status: response.status, body: await response.json().catch(() => ({})) };
      }, { auth, capabilityId, payload, extra });
    },
  };
}

/** A business write through the API, used only for environment set-up. */
export async function business(page: Page, auth: string, capabilityId: string,
                               payload: Record<string, unknown>) {
  const reference = `e2e-${Date.now()}-${Math.random().toString(16).slice(2, 8)}`;
  const needsReference = await page.evaluate(async ({ auth, capabilityId }) => {
    const response = await fetch(`/v1/capabilities/${capabilityId}`, {
      headers: { authorization: `Bearer ${auth}` },
    });
    if (!response.ok) return false;
    const body = await response.json() as { input_schema?: { properties?: object } };
    return Object.prototype.hasOwnProperty.call(
      body.input_schema?.properties ?? {}, 'command_ref');
  }, { auth, capabilityId });
  const body = needsReference ? { ...payload, command_ref: reference } : payload;
  const result = await api(page).call(auth, capabilityId, body, { command_ref: reference });
  expect(result.status, `${capabilityId}: ${JSON.stringify(result.body)}`).toBe(200);
  return result.body.result as Record<string, unknown>;
}

/** Read a business fact straight from PostgreSQL (`\\s+` is flattened first). */
export function sql(query: string): string {
  const flat = query.replace(/\s+/g, ' ').trim();
  return execFileSync('docker',
    ['exec', '-i', process.env.FFWMS_E2E_CONTAINER ?? 'postgres', 'psql', '-X',
      '-U', process.env.FFWMS_PGUSER ?? 'factoryflow', '-d', process.env.FFWMS_E2E_DB ?? 'factoryflow_e2e',
      '-tAc', flat], { encoding: 'utf8' }).trim();
}

/** Re-run the identical business assertions at the touch station when explicitly requested. */
export async function openStation(page:Page, module:string) {
  if(process.env.FFWMS_FIELD_TEST!=='1') return page.goto('/app/'+module);
  await page.setViewportSize({width:390,height:844});
  await page.goto('/app/pda/'+(module==='inventory'?'balances':module));
  expect(await page.evaluate(() => navigator.maxTouchPoints)).toBeGreaterThan(0);
  await expect(page.locator('.fieldScope')).toBeVisible();
  if(module!=='inventory') await expect(page.locator('.stationGuide input')).toBeVisible();
}

export async function activate(control: Locator) {
  if (process.env.FFWMS_FIELD_TEST === '1') await control.tap();
  else await control.click();
}

/** Switch the header's business scope (a filter over the server scope). */
export async function selectWarehouse(page: Page, code: string) {
  const selector=page.url().includes('/app/pda/')?'.fieldScope':'.ffwms-scope-bar';
  const bar = page.locator(selector+' .ant-select').first();
  await bar.click();
  await page.keyboard.type(code);
  const option = page.locator('.ant-select-dropdown:visible .ant-select-item-option')
    .filter({ hasText: code }).first();
  await option.waitFor({ timeout: 20_000 });
  await option.click();
  await expect(page.locator(selector)).toContainText(code);
  // the "scope switched" toast sits over the toolbar; wait it out so clicks are not intercepted
  await expect(page.locator('.ant-message-notice')).toHaveCount(0, { timeout: 15_000 })
    .catch(() => undefined);
}

/** Click a picker and search for a code before choosing. */
export async function searchPick(page: Page, selector: import('@playwright/test').Locator,
                                 code: string) {
  await selector.click();
  await page.keyboard.type(code);
  const option = page.locator('.ant-select-dropdown:visible .ant-select-item-option')
    .filter({ hasText: code }).first();
  await option.waitFor({ timeout: 20_000 });
  await option.click();
}

export async function selectOwner(page: Page, code: string) {
  const owner = page.locator('.ffwms-scope-bar .ant-select').last();
  await searchPick(page, owner, code);
  await expect(owner).toContainText(code);
}

/** Make sure a table row is expanded. */
export async function expandRow(page: Page, name: RegExp) {
  const row = page.getByRole('row', { name }).first();
  await row.waitFor({ timeout: 30_000 });
  const collapsed = row.getByRole('button', { name: '展开行' });
  if (await collapsed.count() > 0) await collapsed.click();
  await expect(row.getByRole('button', { name: '关闭行' })).toBeVisible();
}

export async function closeOverlays(page: Page) {
  for (let attempt = 0; attempt < 4; attempt += 1) {
    const drawers = page.locator('.ant-drawer-open');
    if (await drawers.count() > 0) {
      const close = drawers.locator('.ant-drawer-close').first();
      if (await close.count() > 0) await close.click().catch(() => undefined);
      else await page.keyboard.press('Escape');
    } else if (await page.locator('.ant-modal-content').count() > 0) {
      await page.keyboard.press('Escape');
    } else {
      return;
    }
    await page.waitForTimeout(250);
  }
  await expect(page.locator('.ant-drawer-open')).toHaveCount(0, { timeout: 10_000 });
}

/** Submit the operation modal that is open and wait for its settled message. */
export async function submitOperation(page: Page, expected?: RegExp) {
  const modal = page.locator('.ant-modal-content').last();
  await activate(modal.getByRole('button', { name: /提\s*交/ }));
  if (expected) {
    await expect(page.getByText(expected).first()).toBeVisible({ timeout: 25_000 });
  }
  await expect(page.locator('.ant-modal-content')).toHaveCount(0, { timeout: 25_000 });
}

/** Choose a location in a picker by typing its code — never by a database id. */
export async function pickLocation(page: Page, container: Locator, code: string) {
  const input = container.locator('.ant-select').last().locator('input');
  await input.click();
  await input.pressSequentially(code, { delay: 40 });
  const option = page.locator('.ant-select-dropdown:visible .ant-select-item-option')
    .filter({ hasText: code });
  await expect(option.first()).toBeVisible({ timeout: 20_000 });
  await option.first().click();
}

/** Open a document's drawer by clicking a plain cell (the code cell holds a copy button). */
export async function openRow(page: Page, code: string) {
  // A leading selection checkbox must not shift the click onto the copy action.
  const row = page.getByRole('row', { name: new RegExp(code) }).first();
  await row.locator('td:not(.ant-table-selection-column)').nth(1).click();
  await expect(page.locator('.ant-drawer-content')).toBeVisible();
}

export interface Fixture {
  suffix: string;
  warehouseId: number;
  warehouseCode: string;
  ownerId: number;
  productId: number;
  sku: string;
  dock: { id: number; code: string };
  staging: { id: number; code: string };
  rack: { id: number; code: string };
}

/** Warehouse set-up: master data, a rack block, a dock and a staging position. */
export async function buildWarehouse(page: Page, auth: string, suffix: string): Promise<Fixture> {
  const owner = await business(page, auth, 'CAP-MD-012', {
    entity: 'owner', action: 'create', code: `C3OWN${suffix}`, name: 'P0006.3 货主',
  }) as { owner_id?: number; id?: number };
  await business(page, auth, 'CAP-MD-012', {
    entity: 'uom', action: 'create', code: 'EA', name: '件',
  }).catch(() => undefined);
  const warehouse = await business(page, auth, 'CAP-MD-012', {
    entity: 'warehouse', action: 'create', code: `C3WH${suffix}`, name: 'P0006.3 仓库',
  }) as { warehouse_id?: number; id?: number };
  const warehouseId = Number(warehouse.warehouse_id ?? warehouse.id);
  const design = {
    kind: 'rack_grid', warehouse_id: warehouseId, zone_code: `C3Z${suffix}`,
    aisles: 1, racks_per_aisle: 1, levels_per_rack: 1, slots_per_level: 4,
    start_x_m: '0', start_y_m: '0', aisle_width_m: '3', rack_spacing_m: '0.2',
    rack_length_m: '2.4', rack_depth_m: '1.2', level_height_m: '1.8',
    capacity: '100', capacity_uom: 'EA', max_weight: '500', storage_mode: 'mixed',
  };
  const preview = await business(page, auth, 'CAP-DSN-002', design);
  await business(page, auth, 'CAP-DSN-003', { ...design, plan_digest: preview.plan_digest });
  const dock = await business(page, auth, 'CAP-WEB-017', {
    warehouse_id: warehouseId, code: `C3DOCK${suffix}`, name: '收货月台', kind: 'dock',
  }) as { location_id: number; code: string };
  const staging = await business(page, auth, 'CAP-WEB-017', {
    warehouse_id: warehouseId, code: `C3STG${suffix}`, name: '暂存位', kind: 'staging',
  }) as { location_id: number; code: string };
  const product = await business(page, auth, 'CAP-MD-013', {
    action: 'create', sku: `C3SKU${suffix}`, name: 'P0006.3 物料', uom: 'EA',
    owner_id: Number(owner.owner_id ?? owner.id), unit_net_weight_kg: '0.5',
  }) as { product: { id: number } };
  const locations = await api(page).call(auth, 'CAP-WEB-008',
    { kind: 'location', warehouse_id: warehouseId, limit: 50 });
  const rack = (locations.body.result as { rows: { id: number; code: string; kind: string }[] })
    .rows.filter((row) => ['shelf', 'bulk', 'pickface'].includes(row.kind))
    .find((row) => row.code.startsWith(`C3Z${suffix}`));
  expect(rack, 'a rack location from the design').toBeTruthy();
  return {
    suffix, warehouseId, warehouseCode: `C3WH${suffix}`,
    ownerId: Number(owner.owner_id ?? owner.id), productId: product.product.id,
    sku: `C3SKU${suffix}`,
    dock: { id: dock.location_id, code: dock.code },
    staging: { id: staging.location_id, code: staging.code },
    rack: { id: rack!.id, code: rack!.code },
  };
}

/** Stock on the shelf through the real receiving + putaway path (environment set-up only). */
export async function stockOnShelf(page: Page, auth: string, fixture: Fixture, qty: string,
                                   tag = 'STK') {
  await business(page, auth, 'CAP-IN-006', {
    order_no: `C3${tag}${fixture.suffix}`, owner_id: fixture.ownerId,
    warehouse_id: fixture.warehouseId, dispatch: true,
    lines: [{ product_id: fixture.productId, expected_qty: qty, uom: 'EA' }],
  });
  const receipt = await business(page, auth, 'CAP-IN-007', {
    inbound_order_id: Number(sql(`select id from inbound_order
      where order_no='C3${tag}${fixture.suffix}'`)),
    receipt_no: `C3${tag}R${fixture.suffix}`, dock_location_id: fixture.dock.id,
  });
  await business(page, auth, 'CAP-IN-008', {
    receipt_id: Number(receipt.receipt_id), line_no: 1, qty,
    hu_allocations: [{ qty }],
  });
  await business(page, auth, 'CAP-PA-004', {
    warehouse_id: fixture.warehouseId,
    demand_ids: [Number(sql(`select id from putaway_demand
      where warehouse_id=${fixture.warehouseId} and state='pending' order by id desc limit 1`))],
  });
  const task = Number(sql(`select id from warehouse_task
    where warehouse_id=${fixture.warehouseId} and kind='putaway' order by id desc limit 1`));
  await business(page, auth, 'CAP-TASK-010', {
    task_id: task, line_no: 1, qty, to_location_id: fixture.rack.id,
  });
  await business(page, auth, 'CAP-PA-005', { task_id: task });
}
