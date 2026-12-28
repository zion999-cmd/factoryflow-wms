import { expect, test } from '@playwright/test';
import { login, relogin, buildWarehouse, selectWarehouse, token, searchPick, submitOperation, sql } from './support/console';

test('维护本仓工位和单向实测距离，按物料设置、核对和停用路由',async({page})=>{
  test.setTimeout(150000);
  await login(page);
  const suffix=Date.now().toString(36).slice(-6).toUpperCase();
  const f=await buildWarehouse(page,await token(page),suffix);
  await relogin(page);
  await page.goto('/app/strategy');
  await selectWarehouse(page,f.warehouseCode);
  await page.locator('.ffwms-scope-bar .ant-select').last().click();
  await page.locator('.ant-select-dropdown:visible .ant-select-item-option').filter({hasText:'C3OWN'+suffix}).click();
  await page.getByRole('tab',{name:'库区路由与工位'}).click();
  const pane=page.getByRole('tabpanel',{name:'库区路由与工位'});
  const modal=page.locator('.ant-modal-content');
  await searchPick(page,pane.locator('.ant-select').first(),f.sku);
  await pane.getByRole('button',{name:'设置优先区'}).click();
  for (const i of [0,1]) {
    await expect(page.locator('.ant-select-dropdown:visible')).toHaveCount(0);
    await searchPick(page,modal.locator('.ant-select-selector').nth(i),'C3Z'+suffix);
    await expect(modal.locator('.ant-select').nth(i)).toContainText('C3Z'+suffix);
  }
  await submitOperation(page,/启用物料路由：已完成/);
  await expect(pane.getByText(/已启用 · 上架优先区/)).toContainText('拣选优先区 C3Z'+suffix);
  await pane.getByRole('button',{name:'新建工位'}).click();
  await modal.getByLabel('工位编码').fill('WS'+suffix);
  await modal.getByLabel('工位名称').fill('原料上架');
  await submitOperation(page,/登记仓库工位：已完成/);
  await searchPick(page,pane.locator('.ant-select').last(),f.rack.code);
  const row=pane.getByRole('row').filter({hasText:'原料上架'});
  await expect(row).toContainText('未知');
  await row.getByRole('button',{name:'登记距离'}).click();
  await modal.getByLabel(/距离（米/).fill('13.5');
  await modal.getByLabel('测量依据').fill('现场量测');
  await submitOperation(page,/登记工位距离：已完成/);
  await expect(row).toContainText('行走 13.500 米');
  await pane.getByRole('button',{name:'停用物料路由'}).click();
  await submitOperation(page,/停用物料路由：已完成/);
  await expect(pane.getByText(/已停用 · 上架优先区/)).toBeVisible();
  expect(sql("select version from strategy_config where warehouse_id="+f.warehouseId+
    " and owner_id="+f.ownerId+" and not enabled and code='warehouse-route:"+f.productId+"'")).toBe('2');
  expect(sql("select distance_m from location_distance where warehouse_id="+f.warehouseId+
    " and from_ref='"+f.rack.code+"' and to_kind='workstation' and to_ref='WS"+suffix+"'")).toBe('13.500');
});
