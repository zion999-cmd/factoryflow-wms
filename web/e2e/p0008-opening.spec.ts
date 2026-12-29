import { expect, test } from '@playwright/test';
import { requestOpening } from './support/opening';
import { APPROVER, login, selectOwner, selectWarehouse, sql, submitOperation } from './support/console';

test('旧仓两表交叉核对，独立复核后建立真实期初和冻结', async ({page,browser}) => {
  test.setTimeout(150_000);
  const {f,tag}=await requestOpening(page);
  const independent=await browser.newContext();
  const count=()=>sql("select count(*) from stock_ledger where warehouse_id="+f.warehouseId);
  try {
    const review=await independent.newPage();
    await login(review,APPROVER);
    await review.getByRole('menuitem',{name:'审批中心'}).click();
    await review.getByRole('row').filter({hasText:'期初建账'}).first().getByRole('button').click();
    const drawer=review.locator('.ant-drawer-content');
    await expect(drawer).toContainText('停写凭证'+tag);
    await expect(drawer).toContainText('冻结单01');
    await expect(drawer).toContainText(f.sku);
    await drawer.getByRole('button',{name:/批\s*准/}).click();
    await expect.poll(()=>sql("select status from approval_request where capability_id='CAP-OPEN-002' and warehouse_id="+f.warehouseId)).toBe('approved');
    expect(count()).toBe('0');
    await page.getByRole('button',{name:'刷新期初申请与回执'}).click();
    await page.getByRole('button',{name:'核清并建账'}).click();
    await page.locator('.ant-modal-content input').fill('实际确认'+tag);
    await submitOperation(page,/确认期初建账：已完成/);
    await expect(page.getByText(/期初已建账/)).toBeVisible();
    await page.reload();
    // The current session restores its scope. Explicitly clear it to test the guard.
    const owner = page.locator('.ffwms-scope-bar .ant-select').last();
    await expect(owner).toContainText('C3OWN' + tag);
    await expect(page.getByText(/期初已建账/)).toBeVisible();
    await owner.hover();
    await owner.locator('.ant-select-clear').click();
    await expect(page.getByText('建账前请选择一个仓库和一个货主。')).toBeVisible();
    await expect(page.getByText('原始过账流水')).toHaveCount(0);
    await selectWarehouse(page,f.warehouseCode);
    await selectOwner(page, 'C3OWN' + tag);
    await expect(page.getByText(/期初已建账/)).toBeVisible();
    await expect(page.getByText('原始过账流水')).toBeVisible();
    expect(count()).toBe('1');
    expect(sql("select on_hand::int||'/'||held::int||'/'||reserved::int from stock_balance where warehouse_id="+f.warehouseId)).toBe('10/2/0');
  }finally{await independent.close();}
});
