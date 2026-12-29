import { role,staff } from './support/staff';
import { expect, test } from '@playwright/test';
import { buildWarehouse, login, selectOwner, stockOnShelf, business, switchUser, selectWarehouse, sql, token } from './support/console';

test('从配置中心启用仓库质量规则，核对版本和独立审批',async({page})=>{
  test.setTimeout(120000);
  await login(page);
  const suffix=Date.now().toString(36).slice(-6).toUpperCase();
  const f=await buildWarehouse(page,await token(page),suffix);
  const agent='quality'+suffix;
  const auth=await token(page);
  await stockOnShelf(page,auth,f,'5');
  await role(page,auth,agent,'质量规则维护岗'+suffix,['return.quality','masterdata.read']);
  await staff(page,auth,agent,agent,{warehouses:[f.warehouseId],owners:[f.ownerId]});
  await switchUser(page,agent);
  await page.goto('/app/config');
  await selectWarehouse(page,f.warehouseCode);
  await page.locator('.ant-card').filter({hasText:'质量转换规则'}).getByRole('link',{name:'进入配置'}).click();
  await selectOwner(page,'C3OWN'+suffix);
  await page.getByRole('button',{name:'读取本仓规则'}).click();
  await expect(page.getByText('内置规则',{exact:true})).toBeVisible();
  const toggle=page.getByRole('checkbox',{name:'可用转质量冻结'});
  await toggle.uncheck();
  await page.getByPlaceholder('变更理由').fill('冻结前先送检');
  await page.getByRole('button',{name:'预览变更'}).click();
  await expect(page.getByText(/可用 → 质量冻结 · 须独立审批/)).toBeVisible();
  const version=()=>sql("select coalesce(max(version),0) from strategy_config where code='quality_rules' and warehouse_id="+f.warehouseId);
  expect(version()).toBe('0');
  await page.getByRole('button',{name:'确认发布本仓规则'}).click();
  await expect(page.getByText(/已发布第 1 版/)).toBeVisible();
  expect(version()).toBe('1');
  await page.getByRole('button',{name:'重新读取并放弃编辑'}).click();
  await expect(page.getByText(/第 1 版 · .*冻结前先送检/)).toBeVisible();
  await expect(toggle).not.toBeChecked();
  await expect(page.getByRole('row').filter({has:toggle})).toContainText('独立审批');
  const identity=Number(sql('select identity_id from stock_balance where location_id='+f.rack.id+' and product_id='+f.productId+' and on_hand>0'));
  await business(page,await token(page),'CAP-IE-003',{
    action:'convert',identity_id:identity,location_id:f.rack.id,qty:'2',to_status:'QUARANTINE',
    command_ref:'QC'+suffix,reason:'复验',
  });
  await page.getByRole('button',{name:'查询实际转换'}).click();
  const applied=page.getByRole('row').filter({hasText:f.sku});
  await expect(applied).toContainText('第 1 版');
  await expect(applied).toContainText('可用 → 待检');
  await expect(applied).toContainText(f.rack.code);
  if(process.env.FFWMS_EVIDENCE) await page.screenshot({path:'../docs/evidence/'+process.env.FFWMS_EVIDENCE+'/quality-policy.png',fullPage:true});
});
