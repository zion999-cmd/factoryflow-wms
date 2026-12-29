import { expect, test } from '@playwright/test';
import { stockOnShelf, login, relogin, buildWarehouse, selectOwner, selectWarehouse, token, searchPick, submitOperation, sql } from './support/console';

test('维护本仓工位和单向实测距离，按物料设置、核对和停用路由',async({page})=>{
  test.setTimeout(150000);
  await login(page);
  const suffix=Date.now().toString(36).slice(-6).toUpperCase();
  const f=await buildWarehouse(page,await token(page),suffix);
  await relogin(page);
  await page.goto('/app/strategy');
  await selectWarehouse(page,f.warehouseCode);
  await selectOwner(page, 'C3OWN' + suffix);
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
  await stockOnShelf(page,await token(page),f,'6','POL');
  await pane.getByRole('button',{name:'停用物料路由'}).click();
  await submitOperation(page,/停用物料路由：已完成/);
  await expect(pane.getByText(/已停用 · 上架优先区/)).toBeVisible();
  await pane.getByRole('button',{name:'路由版本与引用'}).click();
  const evidence=page.locator('.ant-drawer-content:visible');
  await expect(evidence).toContainText('第 2 版 · 停用');
  await expect(evidence).toContainText('第 1 版 · 启用');
  await evidence.getByRole('tab',{name:'上架任务'}).click();
  await expect(evidence).toContainText('路由第 1 版 · 优先区 C3Z'+suffix);
  await expect(evidence).toContainText('建议库位 '+f.rack.code);
  if (process.env.FFWMS_EVIDENCE) await page.screenshot({path:'../docs/evidence/'+process.env.FFWMS_EVIDENCE+'/route-history.png'});
  expect(sql("select version from strategy_config where warehouse_id="+f.warehouseId+
    " and owner_id="+f.ownerId+" and not enabled and code='warehouse-route:"+f.productId+"'")).toBe('2');
  expect(sql("select distance_m from location_distance where warehouse_id="+f.warehouseId+
    " and from_ref='"+f.rack.code+"' and to_kind='workstation' and to_ref='WS"+suffix+"'")).toBe('13.500');
});
