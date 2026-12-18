import { expect, test, type Page } from '@playwright/test';
import { APPROVER, buildWarehouse, login, relogin, selectWarehouse, sql,
  stockOnShelf, submitOperation, token } from './support/console';
import { role, staff } from './support/staff';

const evidence = process.env.FFWMS_EVIDENCE
  ? '../docs/evidence/' + process.env.FFWMS_EVIDENCE : '../docs/evidence/p0007/incidents';

test('异常登记、独立判定、审批恢复、核销、实物处置与结案', async ({ page, browser }) => {
  test.setTimeout(180_000);
  const errors: string[] = [];
  const watch = (p: Page) => p.on('response', r => { if (r.status() >= 500) errors.push(new URL(r.url()).pathname); });
  watch(page);
  await login(page);
  const auth = await token(page);
  const suffix = Date.now().toString(36).slice(-6).toUpperCase();
  const f = await buildWarehouse(page, auth, suffix);
  const lead = 'judge' + suffix;
  await role(page, auth, lead, '独立判定岗' + suffix,
    ['stock.read', 'incident.read', 'incident.decide', 'masterdata.read']);
  await staff(page, auth, lead, lead, { warehouses: [f.warehouseId], owners: [f.ownerId] });
  await relogin(page);
  await stockOnShelf(page, await token(page), f, '10');
  const reference = 'DMG' + suffix;
  const stock = () => sql('select sum(on_hand)::int, sum(held)::int from stock_balance where product_id=' + f.productId);
  const open = async (p: Page) => {
    await p.goto('/app/incidents');
    await p.getByRole('button', { name: reference }).click();
    return p.locator('.ant-drawer-content:visible');
  };
  const act = async (p: Page, label: string, note: string) => {
    await p.locator('.ant-drawer-content:visible').getByRole('button', { name: label }).click();
    const modal = p.locator('.ant-modal-content');
    await modal.locator('textarea').fill(note);
    await modal.getByLabel('凭据或关联单号').fill(reference + label);
    await submitOperation(p, new RegExp(label + '：已完成'));
  };
  await page.goto('/app/inventory');
  await selectWarehouse(page, f.warehouseCode);
  await page.getByRole('row').filter({ hasText: f.sku }).getByRole('button', { name: '登记异常' }).click();
  const modal = page.locator('.ant-modal-content');
  await modal.getByLabel('发现单号').fill(reference);
  for (const [index, label] of ['保管', '损毁'].entries()) {
    await modal.locator('.ant-select-selector').nth(index).click();
    await page.locator('.ant-select-dropdown:visible .ant-select-item-option').filter({ hasText: label }).click();
  }
  await modal.getByLabel('影响数量').fill('4');
  await modal.getByLabel('发现情况').fill('破损四件');
  await modal.getByLabel('凭据或关联单号').fill('照片' + suffix);
  await submitOperation(page, /登记异常：已完成/);
  expect(stock()).toBe('10|4');
  await page.getByRole('tab', { name: '库存保护' }).click();
  const protectedRow = page.getByRole('row').filter({ hasText: f.sku });
  await expect(protectedRow).toContainText('异常隔离');
  await expect(protectedRow.getByRole('button', { name: '办理解冻' })).toHaveCount(0);
  await protectedRow.getByRole('button', { name: reference }).click();
  await expect(page.locator('.ant-drawer-content:visible').getByText('待调查', { exact: true })).toBeVisible();
  const drawer = await open(page);
  await act(page, '记录调查结论', '核实无法修复');
  await expect(drawer.getByText('待判定', { exact: true })).toBeVisible();
  await expect(drawer.getByRole('button', { name: '判定报废' })).toHaveCount(0);
  const judge = await browser.newPage();
  watch(judge);
  await login(judge, lead);
  const decision = await open(judge);
  await act(judge, '判定报废', '核对证据同意报废');
  await expect(decision.getByText('待审批核销', { exact: true })).toBeVisible();
  await judge.close();
  await drawer.getByRole('button', { name: '刷新原案' }).click();
  await drawer.getByRole('button', { name: '申请报废审批' }).click();
  await expect(drawer.getByText('待独立审批', { exact: true })).toBeVisible();
  expect(stock()).toBe('10|4');
  const approver = await browser.newPage();
  watch(approver);
  await login(approver, APPROVER);
  await approver.getByRole('menuitem', { name: '审批中心' }).click();
  await approver.getByRole('button', { name: /^[0-9a-f]{8}…$/ }).first().click();
  await approver.getByRole('button', { name: /批\s*准/ }).click();
  await expect(approver.locator('.ant-drawer').getByText('可执行')).toBeVisible();
  await approver.close();
  await open(page);
  await drawer.getByRole('button', { name: '批准后核销' }).click();
  await expect(drawer.getByText('已核销待实物处置', { exact: true })).toBeVisible();
  await expect(drawer.getByRole('button', { name: '核实结案' })).toHaveCount(0);
  expect(stock()).toBe('6|0');
  await page.screenshot({ animations: 'disabled', path: evidence + '/screenshots/posted.png', fullPage: true });
  await act(page, '确认实物处置', '移交现场回收组');
  await act(page, '核实结案', '核对交接与扣减');
  await expect(drawer.getByText('已结案', { exact: true })).toBeVisible();
  expect(sql("select count(*) from stock_ledger where movement_type='scrap' and qty_change=-4 and product_id=" +
    f.productId)).toBe('1');
  expect(stock()).toBe('6|0');
  await page.screenshot({ animations: 'disabled', path: evidence + '/screenshots/closed.png', fullPage: true });
  expect(errors).toEqual([]);
});
