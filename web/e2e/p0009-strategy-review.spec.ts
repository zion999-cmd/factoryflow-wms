import {expect,test} from '@playwright/test';
import {login,searchPick,sql,buildWarehouse,token,relogin,selectWarehouse,selectOwner,submitOperation} from './support/console';
import {role,staff} from './support/staff';

test('发布策略审批流程，经办制单、独立核对双区路由、原申请接续发布',async({page,browser})=>{
  test.setTimeout(180000);
  await login(page);
  const suffix=Date.now().toString(36).slice(-6).toUpperCase();
  const f=await buildWarehouse(page,await token(page),suffix);
  await relogin(page);
  const reviewer='rule'+suffix;
  const auth=await token(page);
  await role(page,auth,reviewer,'路由复核'+suffix,['approval.read','approval.decide']);
  await staff(page,auth,reviewer,reviewer,{warehouses:[f.warehouseId],owners:[f.ownerId]});
  async function topic(){
    await page.goto('/app/config/flows');
    await page.locator('.ant-select').filter({hasText:'期初建账'}).first().click();
    await page.locator('.ant-select-dropdown:visible .ant-select-item-option').filter({hasText:'仓储策略发布'}).click();
    await expect(page.locator('.ff-flow-node').filter({hasText:'仓储策略发布'})).toBeVisible();
  }
  await topic();
  await page.locator('.ff-flow-node').filter({hasText:'独立签核'}).click();
  await searchPick(page,page.locator('.ant-select').filter({hasText:'添加处理岗位'}),reviewer);
  await expect(page.getByText('路由复核'+suffix,{exact:false}).first()).toBeVisible();
  await page.getByPlaceholder('填写保存或发布原因').fill('高风险仓内策略');
  await page.getByRole('button',{name:'保存草稿'}).click();
  await expect(page.getByText(/最近版本 .*草稿/)).toBeVisible();
  await page.getByPlaceholder('填写保存或发布原因').fill('实际配置执行前独立核对');
  await page.getByRole('button',{name:'比较并预览发布'}).click();
  await page.getByRole('button',{name:'确认发布'}).click();
  await expect(page.getByText(/生效版 \d+/)).toBeVisible();

  await page.goto('/app/strategy');
  await selectWarehouse(page,f.warehouseCode);
  await selectOwner(page,'C3OWN'+suffix);
  await page.getByRole('tab',{name:'库区路由与工位'}).click();
  const pane=page.getByRole('tabpanel',{name:'库区路由与工位'});
  await searchPick(page,pane.locator('.ant-select').first(),f.sku);
  await pane.getByRole('button',{name:'设置优先区'}).click();
  const modal=page.locator('.ant-modal-content');
  for(const index of [0,1]){
    await expect(page.locator('.ant-select-dropdown:visible')).toHaveCount(0);
    await searchPick(page,modal.locator('.ant-select-selector').nth(index),'C3Z'+suffix);
    await expect(modal.locator('.ant-select').nth(index)).toContainText('C3Z'+suffix);
  }
  await modal.getByRole('button',{name:/^提\s*交$/}).click();
  const reviewDialog=page.getByRole('dialog',{name:'仓储策略变更预览'});
  await expect(reviewDialog).toContainText('拣选优先区 C3Z'+suffix);
  await reviewDialog.getByRole('button',{name:'提交独立审批'}).click();
  await expect(reviewDialog).toContainText('申请人');
  const key=sql("select approval_id from approval_request where capability_id='CAP-RES-015' and warehouse_id="+f.warehouseId);
  const version=()=>sql("select coalesce(max(version),0) from strategy_config where warehouse_id="+f.warehouseId+
    " and owner_id="+f.ownerId+" and code='warehouse-route:"+f.productId+"'");
  expect(version()).toBe('0');
  const review=await browser.newPage();
  await login(review,reviewer);
  await review.goto('/app/approvals/'+key);
  const drawer=review.locator('.ant-drawer-content');
  await expect(drawer).toContainText('上架优先区 C3Z'+suffix);
  await expect(drawer).toContainText(f.sku);
  await drawer.getByPlaceholder('填写本步处理意见').fill('核对双区合法、在办不变');
  await drawer.getByRole('button',{name:/批\s*准/}).click();
  await expect(drawer).toContainText('已批准，等待业务执行');
  expect(version()).toBe('0');
  await review.close();
  await page.goto('/app/approvals/'+key);
  await page.getByRole('button',{name:'按原审批发布'}).click();
  await submitOperation(page,/正式发布仓储策略：已完成/);
  expect(version()).toBe('1');
  expect(sql("select status from approval_request where approval_id='"+key+"'")).toBe('consumed');
  await topic();
  await page.getByPlaceholder('填写保存或发布原因').fill('本轮仓储策略验证完毕');
  await page.getByRole('button',{name:'预览停用'}).click();
  await page.getByRole('button',{name:'确认停用'}).click();
  await expect(page.getByText(/最近版本 .*已停用/)).toBeVisible();
});
