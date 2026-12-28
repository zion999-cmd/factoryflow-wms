import { expect, test } from '@playwright/test';
import { role, staff } from './support/staff';
import { buildWarehouse, login, relogin, selectWarehouse, sql, switchUser, token } from './support/console';

test('新仓向导按货主覆盖岗位，不给读取岗展示人员账号或模板写权限', async ({page}) => {
  await login(page);
  const suffix = Date.now().toString(36).slice(-6).toUpperCase();
  const f = await buildWarehouse(page,await token(page),suffix);
  await relogin(page);
  const auth = await token(page);
  await page.goto('/app/config/onboarding');
  await selectWarehouse(page,f.warehouseCode);
  const shipping = page.getByRole('checkbox', { name: '发运暂存区' });
  await expect(shipping).toBeChecked();
  await page.getByText('发运暂存区', { exact: true }).click();
  await expect(shipping).not.toBeChecked();
  await page.getByRole('button',{name:'预览变更'}).click();
  const preview=page.locator('.ant-card',{hasText:'② 预览结果'});
  await expect(preview.getByRole('row')).toHaveCount(3);
  await expect(preview).not.toContainText('发运暂存区');
  await page.getByRole('button',{name:/应用（需全局配置权限/}).click();
  await expect(page.getByText(/已按预览创建功能区：已完成/).first()).toBeVisible();
  expect(sql("select string_agg(code,',' order by code) from zone where warehouse_id="+f.warehouseId+
    " and code in ('STORAGE','RECEIVING','SHIPPING')")).toBe('RECEIVING,STORAGE');
  expect(sql("select actor_id from audit_event where action='onboarding.template_applied' and entity_id='"+
    f.warehouseId+"'")).toBe('admin');
  const code='RD'+suffix;
  await role(page,auth,code,'开仓核实',['masterdata.read']);
  await staff(page,auth,code,code,{warehouses:[f.warehouseId],owners:[f.ownerId]});
  await switchUser(page,code);
  await page.goto('/app/config/onboarding');
  await selectWarehouse(page,f.warehouseCode);
  const receiving=page.getByRole('row',{name:/收货岗位/});
  await expect(receiving).toContainText('1/1 个启用货主');
  await expect(receiving).not.toContainText('admin');
  await expect(page.getByRole('row',{name:/上架派工/})).toBeVisible();
  await page.getByRole('button',{name:'预览变更'}).click();
  await expect(page.getByRole('button',{name:/应用（需全局配置权限/})).toBeDisabled();
  const bar=page.locator('.ffwms-scope-bar .ant-select').last();
  await bar.click();
  await page.locator('.ant-select-dropdown:visible .ant-select-item-option')
    .filter({hasText:'C3OWN'+suffix}).click();
  await expect(bar).toContainText('C3OWN'+suffix);
  await expect(page.getByRole('button',{name:/应用（需全局配置权限/})).toHaveCount(0);
  await expect(receiving).toContainText('1/1 个启用货主');
});
