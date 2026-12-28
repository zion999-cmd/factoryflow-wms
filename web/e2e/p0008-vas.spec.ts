import { expect, test } from '@playwright/test';
import { reviewed } from './support/review';
import { PASSWORD, switchUser, buildWarehouse, login, relogin, selectWarehouse,
  sql, submitOperation, token, stockOnShelf } from './support/console';

test('计划员安排检查，现场扫码认领并核实，不改动库存流水', async ({ page }) => {
  test.setTimeout(150_000);
  await login(page);
  const suffix = Date.now().toString(36).slice(-6).toUpperCase();
  const f = await buildWarehouse(page, await token(page), suffix);
  await relogin(page);
  const auth = await token(page);
  await stockOnShelf(page, auth, f, '10');
  const postings = () => sql('select count(*) from stock_ledger where warehouse_id='+f.warehouseId);
  const before = postings();
  async function prepare(path: string, data: Record<string, unknown>) {
    const r = await page.request.post('/v1/admin/' + path, { headers: { authorization: 'Bearer ' + auth }, data });
    expect(r.status(), path).toBe(200);
  }
  async function person(who: string, permissions: string[]) {
    await prepare('roles', { code: who, name: who, permissions: [
      'masterdata.read', 'stock.read', 'task.read', ...permissions,
    ] });
    await prepare('principals', { code: who, kind: 'user', password: PASSWORD });
    await prepare('principals/' + who + '/scopes', { warehouse_ids: [f.warehouseId], owner_ids: [f.ownerId] });
    await reviewed(page, auth, 'principals/' + who + '/roles', { role_code: who }, who, 'grant');
  }
  await person('vp'+suffix, ['task.write']);
  await person('vw'+suffix, ['task.execute','task.post','hu.write']);
  await switchUser(page,'vp'+suffix);
  await page.goto('/app/operations');
  await selectWarehouse(page, f.warehouseCode);
  await page.locator('.ffwms-scope-bar .ant-select').last().click();
  await page.locator('.ant-select-dropdown:visible .ant-select-item-option').filter({ hasText: 'C3OWN' + suffix }).click();
  await page.getByRole('tab', { name: '增值作业' }).click();
  await page.getByRole('row').filter({hasText:f.sku}).getByRole('button',{name:'加入作业'}).click();
  await page.getByRole('button',{name:'填写作业指令'}).click();
  const inputs = page.locator('.ant-modal-content input');
  await inputs.nth(0).fill(suffix);
  await inputs.nth(1).fill('检查包装外观');
  await inputs.nth(2).fill('3');
  await submitOperation(page,/下达检查：已完成/);
  const number = 'VAS-'+f.warehouseId+'-'+suffix;
  await expect(page.getByText('检查 · '+number)).toBeVisible();
  await expect(page.getByRole('button',{name:'本人认领'})).toHaveCount(0);
  await switchUser(page,'vw'+suffix);
  await page.setViewportSize({width:390,height:844});
  await page.goto('/app/pda');
  for (const [i,code] of [f.warehouseCode,'C3OWN'+suffix].entries()) {
    await page.locator('.fieldScope .ant-select').nth(i).click();
    await page.locator('.ant-select-dropdown:visible .ant-select-item-option').filter({ hasText:code }).click();
  }
  await page.getByRole('link',{name:'增值作业'}).click();
  await page.getByLabel('扫描增值作业号').fill(number);
  await page.getByLabel('扫描增值作业号').press('Enter');
  await expect(page.getByText('清除扫码条件 · '+number)).toBeVisible();
  await expect(page.getByRole('button',{name:'取消作业'})).toHaveCount(0);
  await page.getByRole('button',{name:'本人认领'}).click();
  await submitOperation(page,/认领增值作业：已完成/);
  await page.getByRole('button',{name:'核实现场'}).click();
  await inputs.nth(0).fill(f.rack.code);
  await inputs.nth(1).fill(f.sku);
  await inputs.nth(2).fill('3');
  await inputs.nth(3).fill('包装齐整无渗漏');
  await submitOperation(page,/登记检查：已完成/);
  await expect(page.getByText(/完成依据 · 包装齐整无渗漏/)).toBeVisible();
  expect(postings()).toBe(before);
  expect(sql("select state from warehouse_task where task_no='"+number+"'")).toBe('closed');
});
