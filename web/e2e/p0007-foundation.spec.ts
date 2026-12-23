/**
 * P0007 foundation — browser acceptance for the configuration surface.
 *
 * Two scenarios, both driven through the product:
 *
 * 1. **Configuration**: standard definitions (fixed vocabulary read-only, a maintainable category
 *    created/edited/disabled), business partners (create with an owner link, edit the name), and
 *    the onboarding wizard (preview → apply → readiness check) — with the database read back to
 *    prove what the template did and, just as importantly, what it did *not* do.
 * 2. **Scale and choice**: a warehouse with 240 locations, where the master-data list pages on the
 *    server (search finds a code that is not on page one) and a business form selects that
 *    location through the picker instead of asking for a database id.
 */
import { execFileSync } from 'node:child_process';
import { expect, test } from '@playwright/test';
import { api, business, buildWarehouse, closeOverlays, login, relogin, searchPick, selectWarehouse,
  sql, stockOnShelf, submitOperation, token,
} from './support/console';

const EVIDENCE = process.env.FFWMS_EVIDENCE
  ? `../docs/evidence/${process.env.FFWMS_EVIDENCE}` : '../docs/evidence/p0007/foundation/screenshots';

test('P0007-A 标准定义、业务伙伴与初始化向导', async ({ page }) => {
  test.setTimeout(300_000);
  await login(page);
  let auth = await token(page);
  const suffix = Date.now().toString(36).slice(-5).toUpperCase();
  const fixture = await buildWarehouse(page, auth, suffix);
  await relogin(page);
  auth = await token(page);

  // ---------------------------------------------------------------- definitions
  await page.goto('/app/config/definitions');
  await expect(page.getByRole('heading', { name: '标准定义' })).toBeVisible();
  // A fixed vocabulary is published by the application and says so.
  await expect(page.getByText('该组由系统发布，只读')).toBeVisible();
  await expect(page.getByRole('cell', { name: '暂存区' }).first()).toBeVisible();

  await page.getByRole('tab', { name: '物料分类' }).click();
  const categoryCode = `E2ECAT${suffix}`;
  await page.getByRole('button', { name: '新增分类' }).click();
  const dialog = page.getByRole('dialog');
  await dialog.getByPlaceholder('分类代码').fill(categoryCode);
  await dialog.getByPlaceholder('分类名称').fill('E2E 分类');
  await submitOperation(page, /新增分类：已完成/);
  await expect(page.getByRole('cell', { name: categoryCode })).toBeVisible({ timeout: 20_000 });
  expect(sql(`select name from definition_item where group_code='product.category' and code='${categoryCode}'`))
    .toBe('E2E 分类');

  // Disabling keeps the history but stops new use.
  const row = page.getByRole('row', { name: new RegExp(categoryCode) });
  await row.getByRole('button', { name: /停\s*用/ }).click();
  await expect.poll(() => sql(`select active from definition_item
    where group_code='product.category' and code='${categoryCode}'`), { timeout: 20_000 })
    .toBe('f');
  await page.screenshot({ path: `${EVIDENCE}/a1-definitions.png`, fullPage: true });

  // ---------------------------------------------------------------- partners
  await page.goto('/app/config/partners');
  await expect(page.getByRole('heading', { name: '业务伙伴' })).toBeVisible();
  const partnerCode = `E2ESUP${suffix}`;
  await closeOverlays(page);
  await page.getByRole('button', { name: '新建伙伴' }).click();
  const partnerDialog = page.getByRole('dialog');
  await partnerDialog.getByPlaceholder('伙伴代码').fill(partnerCode);
  await partnerDialog.getByPlaceholder('伙伴名称').fill('E2E 供应商');
  // The owner link is a real choice: the partner belongs to specific owners, chosen by name.
  // The owner is searched on the server, like every other object picker.
  await searchPick(page, partnerDialog.locator('.ant-select').last(), `C3OWN${suffix}`);
  // The picker closes itself on selection; an extra Escape would close the dialog instead.
  await expect(page.locator('.ant-select-dropdown:visible')).toHaveCount(0, { timeout: 10_000 });
  await submitOperation(page, /新建伙伴：已完成/);
  await expect(page.getByRole('cell', { name: partnerCode })).toBeVisible({ timeout: 20_000 });
  // The owner link is a real row, not a property copied onto the partner.
  expect(Number(sql(`select count(*) from partner_owner po
    join partner p on p.id = po.partner_id where p.code='${partnerCode}'`))).toBe(1);
  await page.screenshot({ path: `${EVIDENCE}/a2-partners.png`, fullPage: true });

  // ---------------------------------------------------------------- onboarding
  await page.goto('/app/config/onboarding');
  await selectWarehouse(page, fixture.warehouseCode);
  await expect(page.getByRole('heading', { name: '初始化向导' })).toBeVisible();
  const zonesBefore = Number(sql(`select count(*) from zone
    where warehouse_id=${fixture.warehouseId}`));
  const locationsBefore = Number(sql(`select count(*) from location
    where warehouse_id=${fixture.warehouseId}`));

  await page.getByRole('button', { name: '预览变更' }).click();
  await expect(page.getByText('② 预览结果')).toBeVisible({ timeout: 20_000 });
  await page.getByRole('button', { name: /应用（需全局配置权限）/ }).click();
  // The apply is a direct submission (no form): it reports through the message channel.
  await expect(page.getByText(/已按预览创建功能区：已完成/).first())
    .toBeVisible({ timeout: 25_000 });
  await expect.poll(() => Number(sql(`select count(*) from zone
    where warehouse_id=${fixture.warehouseId}`)), { timeout: 20_000 })
    .toBeGreaterThan(zonesBefore);
  // The template created zones only: no location, no capacity, no stock.
  expect(Number(sql(`select count(*) from location where warehouse_id=${fixture.warehouseId}`)))
    .toBe(locationsBefore);
  // The readiness check reflects real facts and is not a green badge.
  await expect(page.getByText('上线前配置检查')).toBeVisible();
  await expect(page.getByRole('row', { name: /库位/ }).first()).toBeVisible();
  await page.screenshot({ path: `${EVIDENCE}/a3-onboarding.png`, fullPage: true });
});

test('P0007-B 240 库位的服务端分页、搜索与选择', async ({ page }) => {
  test.setTimeout(300_000);
  await login(page);
  let auth = await token(page);
  const suffix = Date.now().toString(36).slice(-5).toUpperCase();
  const fixture = await buildWarehouse(page, auth, suffix);

  // A real rack block with 240 locations, applied through the Designer (not inserted into SQL).
  const design = {
    kind: 'rack_grid', warehouse_id: fixture.warehouseId, zone_code: `BULK${suffix}`,
    aisles: 2, racks_per_aisle: 5, levels_per_rack: 4, slots_per_level: 6,
    start_x_m: '10', start_y_m: '10', aisle_width_m: '3', rack_spacing_m: '0.2',
    rack_length_m: '2.4', rack_depth_m: '1.2', level_height_m: '1.8',
    capacity: '100', capacity_uom: 'EA', max_weight: '500', storage_mode: 'mixed',
  };
  const preview = await api(page).call(auth, 'CAP-DSN-002', design);
  expect(preview.status, JSON.stringify(preview.body)).toBe(200);
  const applied = await api(page).call(auth, 'CAP-DSN-003', {
    ...design,
    plan_digest: (preview.body.result as { plan_digest: string }).plan_digest,
  });
  expect(applied.status, JSON.stringify(applied.body)).toBe(200);
  // Real stock on a shelf, so the movement form has something to pick from.
  await stockOnShelf(page, auth, fixture, '3', 'B7');
  const created = Number(sql(`select count(*) from location
    where warehouse_id=${fixture.warehouseId}`));
  expect(created).toBeGreaterThanOrEqual(240);
  const lastCode = sql(`select code from location where warehouse_id=${fixture.warehouseId}
    order by code desc limit 1`);

  await relogin(page);
  auth = await token(page);

  // The list is paged on the server: the last code is not on page one, but search finds it.
  await page.goto('/app/masterdata');
  await selectWarehouse(page, fixture.warehouseCode);
  await page.getByText('库位', { exact: true }).first().click();
  await expect(page.getByText(/共 \d+ 条（已按筛选条件统计）/)).toBeVisible({ timeout: 30_000 });
  await page.getByPlaceholder('搜索代码 / 名称').fill(lastCode);
  await expect(page.getByRole('cell', { name: lastCode }).first())
    .toBeVisible({ timeout: 30_000 });
  await page.screenshot({ path: `${EVIDENCE}/b1-masterdata-paging.png`, fullPage: true });

  // A business form selects it through the picker: no database id is ever typed.
  await page.goto('/app/operations');
  await selectWarehouse(page, fixture.warehouseCode);
  await page.getByRole('button', { name: '创建移库单' }).click();
  const create = page.getByRole('dialog');
  await create.getByLabel('单号').fill(`B7MV${suffix}`);
  // The stock identity is chosen from real stock; the target location from the server-side
  // location search. No database id is typed anywhere.
  await create.locator('.ant-select').first().click();
  // One input event, not per-character: the picker refetches on every keystroke, and a stream of
  // requests keeps the list re-rendering while the click waits for it to settle.
  await page.keyboard.insertText(fixture.sku);
  await page.waitForTimeout(800);
  await page.locator('.ant-select-dropdown:visible .ant-select-item-option').first().click();
  await create.locator('input[placeholder="数量"]').fill('1');
  // The destination is chosen from the server-side location search: the source came from the
  // stock itself, and no database id is typed anywhere.
  const targetInput = create.locator('.ant-select').nth(2).locator('input');
  await targetInput.click();
  await targetInput.pressSequentially(lastCode, { delay: 60 });
  const locationOption = page.locator('.ant-select-dropdown:visible .ant-select-item-option')
    .filter({ hasText: lastCode });
  await expect(locationOption.first()).toBeVisible({ timeout: 20_000 });
  await locationOption.first().click();
  await submitOperation(page, /创建移库 \/ 调拨单：已完成/);
  expect(sql(`select count(*) from transfer_order where order_no='B7MV${suffix}'`)).toBe('1');
  await page.screenshot({ path: `${EVIDENCE}/b2-picker-selection.png`, fullPage: true });
});

test('实施岗下载模板、预览并原子导入物料', async ({ page }) => {
  await login(page);
  const suffix = Date.now().toString(36).slice(-6).toUpperCase();
  const f = await buildWarehouse(page, await token(page), suffix);
  await relogin(page);
  await page.goto('/app/config/onboarding');
  await selectWarehouse(page, f.warehouseCode);
  const section = page.locator('.ant-card').filter({ hasText: '主数据批量导入' }).last();
  const downloading = page.waitForEvent('download');
  await section.getByRole('button', { name: '下载导入模板' }).click();
  const download = await downloading;
  const sku = '000' + suffix;
  const template = await download.path();
  const file = execFileSync('../backend/.venv/bin/python', ['-c', `
from openpyxl import load_workbook
from io import BytesIO
import sys
with open(sys.argv[1], "rb") as source:
    book = load_workbook(source)
book.active.append([sys.argv[2], "实施物料", "否", "EA", None, "否", "否", "否", 1.25])
data = BytesIO()
book.save(data)
sys.stdout.buffer.write(data.getvalue())`, template, sku]);
  const input = section.getByLabel('选择导入工作簿');
  if (await input.isDisabled()) {
    await searchPick(page, section.locator('.ant-select-selector').last(), 'C3OWN' + suffix);
  }
  const send = () => input.setInputFiles({ name: 'items.xlsx', mimeType:
    'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', buffer: file });
  await send();
  await expect(section.getByText('预览共 1 条')).toBeVisible();
  const query = `select count(*) from product where sku='${sku}'`;
  expect(sql(query)).toBe('0');
  await section.getByRole('button', { name: '确认整批导入' }).click();
  await expect(section.getByText('已导入，新增 1 条，更新 0 条。')).toBeVisible();
  expect(sql(query + ` and owner_id=${f.ownerId} and not batch_tracked and unit_net_weight_kg=1.25`)).toBe('1');
  await send();
  await expect(section.getByRole('button', { name: '确认整批导入' })).toBeDisabled();
  await expect(section.getByText('冲突', { exact: true })).toBeVisible();
  expect(sql(query)).toBe('1');
});

test('实施岗按筛选跨页查分类与伙伴，切换搜索回到第一页', async ({ page }) => {
  test.setTimeout(300_000);
  await login(page);
  const prefix = 'PG' + Date.now().toString(36).slice(-6).toUpperCase();
  const f = await buildWarehouse(page, await token(page), prefix);
  await relogin(page);
  const auth = await token(page);
  for (let n = 1; n <= 26; n++) {
    const code = prefix + String(n).padStart(2, '0');
    await business(page, auth, 'CAP-CFG-002', {
      action: 'create', group: 'product.category', code, name: '分类' + code,
    });
    await business(page, auth, 'CAP-CFG-007', {
      action: 'create', code, name: '伙伴' + code, roles: ['SUPPLIER'], linked_owner_ids: [f.ownerId],
    });
  }
  for (const path of ['definitions', 'partners']) {
    await page.goto('/app/config/' + path);
    if (path === 'definitions') await page.getByRole('tab', { name: '物料分类' }).click();
    const search = page.getByPlaceholder('搜索代码或名称');
    await search.fill(prefix);
    const cell = (suffix: string) => page.getByRole('cell', { name: prefix + suffix, exact: true });
    await expect(cell('01')).toBeVisible();
    await expect(cell('26')).toHaveCount(0);
    await page.locator('.ant-pagination-item-2').click();
    await expect(cell('26')).toBeVisible();
    await search.fill(prefix + '01');
    await expect(cell('01')).toBeVisible();
    await expect(cell('26')).toHaveCount(0);
  }
});
