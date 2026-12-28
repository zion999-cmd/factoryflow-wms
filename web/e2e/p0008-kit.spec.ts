import { expect, test } from '@playwright/test';
import { reviewed } from './support/review';
import { APPROVER, PASSWORD, switchUser, buildWarehouse, business, login, relogin, selectWarehouse,
  sql, submitOperation, token, stockOnShelf, searchPick } from './support/console';

test('两种组件独立批准后实作并原样撤销', async ({ page, browser }) => {
  test.setTimeout(150_000);
  await login(page);
  const suffix = Date.now().toString(36).slice(-6).toUpperCase();
  const f = await buildWarehouse(page, await token(page), suffix);
  await relogin(page);
  const auth = await token(page);
  async function product(sku: string) {
    const result = await business(page, auth, 'CAP-MD-013', { action: 'create', sku, name: sku,
      uom: 'EA', owner_id: f.ownerId, unit_net_weight_kg: '1' });
    return (result.product as { id: number }).id;
  }
  const other = 'CP' + suffix;
  const second = await product(other);
  const name = 'SET' + suffix;
  const kit = await product(name);
  const location = sql("select code from location where warehouse_id=" + f.warehouseId +
    " and kind in ('bulk','shelf') and id<>" + f.rack.id + " order by id limit 1");
  await stockOnShelf(page, auth, f, '10');
  await stockOnShelf(page, auth, { ...f, productId: second, sku: other }, '10', 'PART');
  const who = 'kit' + suffix;
  async function prepare(path: string, data: Record<string, unknown>) {
    const r = await page.request.post('/v1/admin/' + path, { headers: { authorization: 'Bearer ' + auth }, data });
    expect(r.status(), path).toBe(200);
  }
  await prepare('roles', { code: who, name: who, permissions: [
    'masterdata.read', 'stock.read', 'approval.read', 'kit.execute',
  ] });
  await prepare('principals', { code: who, kind: 'user', password: PASSWORD });
  await prepare('principals/' + who + '/scopes', { warehouse_ids: [f.warehouseId], owner_ids: [f.ownerId] });
  await reviewed(page, auth, 'principals/' + who + '/roles', { role_code: who }, who, 'grant');
  await switchUser(page, who);
  await page.goto('/app/inventory');
  await selectWarehouse(page, f.warehouseCode);
  await page.locator('.ffwms-scope-bar .ant-select').last().click();
  await page.locator('.ant-select-dropdown:visible .ant-select-item-option').filter({ hasText: 'C3OWN' + suffix }).click();
  await page.getByRole('tab', { name: '组套与拆套' }).click();
  const draft = page.locator('.ant-card').filter({ has: page.getByText('组套申请', { exact: true }) }).last();
  await searchPick(page, draft.locator('.ant-select').nth(0), name);
  await searchPick(page, draft.locator('.ant-select').nth(1), location);
  await page.getByPlaceholder('新成套批号').fill('TEST' + suffix);
  await page.getByPlaceholder('成套数量').fill('2');
  for (const sku of [f.sku, other]) {
    await draft.getByRole('row').filter({ hasText: sku }).getByRole('button', { name: '加入组件' }).click();
    await page.getByPlaceholder('组件总用量').last().fill('4');
  }
  const independent = await browser.newContext();
  const stock = (id: number) => sql('select coalesce(sum(on_hand),0)::int from stock_balance where product_id=' + id);
  const counts = () => [f.productId, second, kit].map(stock);
  try {
    const review = await independent.newPage();
    await login(review, APPROVER);
    for (const action of ['整批组合', '原样退回']) {
      if (action === '原样退回') await page.getByRole('button', { name: '原样撤销申请' }).click();
      await page.getByPlaceholder('组合依据或拆回原因').fill(action);
      await page.getByRole('button', { name: '提交独立审批' }).click();
      await expect(page.getByText('申请已登记，等待独立审批。')).toBeVisible();
      await review.getByRole('menuitem', { name: '审批中心' }).click();
      await review.reload();
      await review.getByRole('row').filter({ hasText: '组拆套转换' }).first().getByRole('button').click();
      const drawer = review.locator('.ant-drawer-content');
      await expect(drawer).toContainText(action);
      await expect(drawer).toContainText(f.sku);
      await expect(drawer).toContainText(other);
      await drawer.getByRole('button', { name: /批\s*准/ }).click();
      await expect.poll(() => sql("select status from approval_request where capability_id='CAP-KIT-002' order by id desc limit 1")).toBe('approved');
      expect(counts()).toEqual(action === '整批组合' ? ['10', '10', '0'] : ['6', '6', '2']);
      await page.getByRole('button', { name: '刷新组拆套记录' }).click();
      await page.getByRole('button', { name: '确认实作' }).click();
      await page.locator('.ant-modal-content input').fill('现场证据' + action);
      await submitOperation(page, /组合转换：已完成/);
      expect(counts()).toEqual(action === '整批组合' ? ['6', '6', '2'] : ['10', '10', '0']);
      await review.goto('/app/');
    }
    await expect(page.getByText('已拆回', { exact: true })).toBeVisible();
  } finally {
    await independent.close();
  }
});
