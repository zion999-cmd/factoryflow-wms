import { expect, test } from '@playwright/test';
import { ADMIN, buildWarehouse, login, openRow, relogin, searchPick, selectWarehouse,
  sql, submitOperation, switchUser, token } from './support/console';
import { role, staff } from './support/staff';

const evidence = process.env.FFWMS_EVIDENCE
  ? `../docs/evidence/${process.env.FFWMS_EVIDENCE}` : '../docs/evidence/p0007/review';

test('业务审批从规则预览到本人签核与独立下发', async ({ page }) => {
  test.setTimeout(150_000);
  const failures: string[] = [];
  page.on('response', response => {
    if (response.status() >= 500) failures.push(new URL(response.url()).pathname);
  });
  await login(page);
  const auth = await token(page);
  const suffix = Date.now().toString(36).slice(-6).toUpperCase();
  const doc = 'REVIEW' + suffix;
  const approver = 'sign' + suffix;
  const fixture = await buildWarehouse(page, auth, suffix);
  await role(page, auth, approver, '收货复核岗' + suffix, ['approval.read', 'approval.decide', 'masterdata.read']);
  await staff(page, auth, approver, approver, { warehouses: [fixture.warehouseId], owners: [fixture.ownerId] });
  await relogin(page);
  await page.goto('/app/approvals');
  await selectWarehouse(page, fixture.warehouseCode);
  await page.getByRole('button', { name: '审批规则' }).click();
  const drawer = page.locator('.ant-drawer-content');
  await searchPick(page, drawer.locator('.ant-select-selector').first(), 'C3OWN' + suffix);
  await searchPick(page, drawer.locator('.ant-select-selector').nth(2), '收货复核岗' + suffix);
  await expect(drawer.getByText(/第 1 级/)).toBeVisible();
  await drawer.getByRole('button', { name: '预览规则影响' }).click();
  await expect(drawer.getByText(/待下达 0 单/)).toBeVisible();
  await drawer.getByRole('button', { name: '应用审批规则' }).click();
  const modal = page.locator('.ant-modal-content');
  await modal.getByLabel('变更原因').fill('入库下发前由主管复核');
  await submitOperation(page, /应用审批规则：已完成/);
  await expect(drawer.getByText(/现行规则 · 第 1 版/)).toBeVisible();

  await page.goto('/app/inbound');
  await selectWarehouse(page, fixture.warehouseCode);
  await page.getByRole('button', { name: '新建入库单' }).click();
  await modal.getByLabel('入库单号').fill(doc);
  await searchPick(page, modal.locator('.ant-select-selector').first(), 'C3OWN' + suffix);
  await searchPick(page, modal.locator('.ant-select-selector').nth(1), fixture.sku);
  await modal.locator('input[placeholder="数量"]').fill('6');
  await modal.locator('input[placeholder="单位"]').fill('EA');
  await submitOperation(page, /新建入库单：已完成/);
  await openRow(page, doc);
  await expect(drawer.getByText('未送审')).toBeVisible();
  const dispatch = drawer.getByRole('button', { name: /^下\s*发$/ });
  await expect(dispatch).toHaveCount(0);
  await drawer.getByRole('button', { name: /送\s*审/ }).click();
  await submitOperation(page, /送审业务单据：已完成/);
  await expect(drawer.getByText('待审批', { exact: true })).toBeVisible();
  await expect(dispatch).toHaveCount(0);

  await switchUser(page, approver);
  await page.goto('/app/approvals');
  await expect(page.getByRole('button', { name: '审批规则' })).toHaveCount(0);
  await expect(page.getByText('没有符合条件的审批')).toBeVisible();
  await page.getByRole('button', { name: '业务审批' }).click();
  await page.getByRole('button', { name: doc }).click();
  await expect(page.getByRole('cell', { name: fixture.sku })).toBeVisible();
  await expect(page.getByRole('cell', { name: '6.0000' })).toBeVisible();
  await page.screenshot({ path: evidence + '/review.png', fullPage: true, animations: 'disabled' });
  await page.getByRole('button', { name: /同\s*意/ }).click();
  await modal.getByLabel('审批意见').fill('已核实物料及预计数量');
  await submitOperation(page, /同意业务申请：已完成/);
  await expect(page.getByRole('button', { name: doc })).toHaveCount(0);
  expect(sql("select state from inbound_order where order_no='" + doc + "'")).toBe('draft');
  await switchUser(page, ADMIN);
  await page.goto('/app/inbound');
  await selectWarehouse(page, fixture.warehouseCode);
  await openRow(page, doc);
  await expect(drawer.getByText('已批准，待下达', { exact: true })).toBeVisible();
  await dispatch.click();
  await submitOperation(page, /下发送货单 .*：已完成/);
  await expect(drawer.getByText('已执行', { exact: true })).toBeVisible();
  await drawer.getByText('第 1 次申请 · 已执行').click();
  await expect(drawer.getByText(/已核实物料及预计数量/)).toBeVisible();
  await page.screenshot({ path: evidence + '/dispatch.png', fullPage: true, animations: 'disabled' });
  expect(sql("select state from inbound_order where order_no='" + doc + "'")).toBe('open');
  expect(sql("select string_agg(a.action || ':' || a.actor, ',' order by a.id) from review_action a " +
    "join document_review d on a.review_id=d.id where d.document_no='" + doc + "'"))
    .toBe('submit:' + ADMIN + ',approve:' + approver + ',execute:' + ADMIN);
  expect(sql('select count(*) from stock_balance b join location l on b.location_id=l.id where l.warehouse_id=' +
    fixture.warehouseId)).toBe('0');
  expect(failures).toEqual([]);
});
