import { expect,test } from '@playwright/test';
import { login,searchPick,sql,submitOperation,buildWarehouse,token,relogin,selectWarehouse,expandRow,business } from './support/console';
import { requestOpening } from './support/opening';
import { role,staff } from './support/staff';

test('企业流程发布、双岗期初会签、停用后接续和实际建账',async({page,browser})=>{
  test.setTimeout(180000);
  const {f,tag}=await requestOpening(page,async(auth,id,facility)=>{
    for(const prefix of ['first','last']){
      const code=prefix+id;
      await role(page,auth,code,'期初复核'+code,['approval.read','approval.decide']);
      await staff(page,auth,code,code,{warehouses:[facility.warehouseId],owners:[facility.ownerId]});
    }
    await page.goto('/app/config');
    await page.locator('.ant-card').filter({hasText:'企业流程'}).getByRole('link',{name:'进入配置'}).click();
    await page.locator('.ff-flow-node').filter({hasText:'独立签核'}).click();
    for(const prefix of ['first','last']){
      await searchPick(page,page.locator('.ant-select').filter({hasText:'添加处理岗位'}),prefix+id);
      await expect(page.getByText('期初复核'+prefix+id,{exact:false}).first()).toBeVisible();
    }
    await page.getByRole('button',{name:'检查并模拟'}).click();
    await expect(page.getByText('期初建账 → 独立签核 → 转原业务执行 → 等待正式凭证消费 → 结束')).toBeVisible();
    await page.evaluate(()=>window.scrollTo(0,0));
    await page.screenshot({path:'../docs/evidence/p0009/run/flows.png',fullPage:true});
    await page.getByPlaceholder('填写保存或发布原因').fill('旧仓切换须双人会签');
    await page.getByRole('button',{name:'保存草稿'}).click();
    await expect(page.getByText(/最近版本 .*草稿/)).toBeVisible();
    await page.getByPlaceholder('填写保存或发布原因').fill('应用双人会签');
    await page.getByRole('button',{name:'比较并预览发布'}).click();
    await page.getByRole('button',{name:'确认发布'}).click();
    await expect(page.getByText(/生效版 \d+/)).toBeVisible();
  });
  const key=sql("select approval_id from approval_request where capability_id='CAP-OPEN-002' and warehouse_id="+f.warehouseId);
  const status=()=>sql("select status from approval_request where approval_id='"+key+"'");
  const admin=await browser.newPage();
  await login(admin);
  await admin.goto('/app/config/flows');
  await admin.getByPlaceholder('填写保存或发布原因').fill('下一期切换方案调整');
  await admin.getByRole('button',{name:'预览停用'}).click();
  await expect(admin.getByText(/原版本在办 1 笔/)).toBeVisible();
  await admin.getByRole('button',{name:'确认停用'}).click();
  await expect(admin.getByText(/最近版本 .*已停用/)).toBeVisible();
  await admin.close();
  for(const prefix of ['first','last']){
    const review=await browser.newPage();
    await login(review,prefix+tag);
    await review.goto('/app/approvals/'+key);
    const drawer=review.locator('.ant-drawer-content');
    await expect(drawer).toContainText('待全部签核');
    await expect(drawer).toContainText('停写凭证'+tag);
    if(prefix==='last')await expect(drawer).toContainText('首次核实凭据');
    await drawer.getByPlaceholder('填写本步处理意见').fill(prefix==='first'?'首次核实凭据':'第二岗位复核');
    await drawer.getByRole('button',{name:/批\s*准/}).click();
    await expect(drawer).toContainText(prefix==='first'?'首次核实凭据':'已批准，等待业务执行');
    await expect.poll(status).toBe(prefix==='first'?'requested':'approved');
    expect(sql('select count(*) from stock_balance where warehouse_id='+f.warehouseId)).toBe('0');
    await review.close();
  }
  await page.getByRole('button',{name:'刷新期初申请与回执'}).click();
  await page.getByRole('button',{name:'核清并建账'}).click();
  await page.locator('.ant-modal-content input').fill('建账核实'+tag);
  await submitOperation(page,/确认期初建账：已完成/);
  await expect(page.getByText(/期初已建账/)).toBeVisible();
  expect(status()).toBe('consumed');
  expect(sql("select state from flow_run where warehouse_id="+f.warehouseId)).toBe('done');
  expect(sql("select on_hand::int||'/'||held::int from stock_balance where warehouse_id="+f.warehouseId)).toBe('10/2');
});

test('收货分支按检验结论分流，待检部分不能创建上架任务',async({page})=>{
  test.setTimeout(145000);
  await login(page);
  const tag=Date.now().toString(36).slice(-6).toUpperCase();
  const f=await buildWarehouse(page,await token(page),tag);
  await relogin(page);
  const auth=await token(page);
  async function topic(){
    await page.goto('/app/config/flows');
    await page.locator('.ant-select').filter({hasText:'期初建账'}).first().click();
    await page.locator('.ant-select-dropdown:visible .ant-select-item-option').filter({hasText:'收货后续'}).click();
    await expect(page.locator('.ff-flow-node').filter({hasText:'等待实检与放行'})).toBeVisible();
  }
  await topic();
  await page.locator('.ant-select').filter({hasText:'收货质量'}).click();
  await page.locator('.ant-select-dropdown:visible .ant-select-item-option').filter({hasText:'待检'}).click();
  await page.getByRole('button',{name:'检查并模拟'}).click();
  await expect(page.getByText(/需要检验？ → 由质检岗处置 → 等待实检/)).toBeVisible();
  await page.getByPlaceholder('填写保存或发布原因').fill('启用收货检验分流');
  await page.getByRole('button',{name:'保存草稿'}).click();
  await expect(page.getByText(/最近版本 .*草稿/)).toBeVisible();
  await page.getByPlaceholder('填写保存或发布原因').fill('旧仓新收货适用');
  await page.getByRole('button',{name:'比较并预览发布'}).click();
  await page.getByRole('button',{name:'确认发布'}).click();
  await expect(page.getByText(/生效版 \d+/)).toBeVisible();
  const order=await business(page,auth,'CAP-IN-006',{order_no:'FL'+tag,warehouse_id:f.warehouseId,owner_id:f.ownerId,dispatch:true,
    lines:[{product_id:f.productId,expected_qty:'6',uom:'EA'}]});
  const receipt=await business(page,auth,'CAP-IN-007',{receipt_no:'RCV'+tag,inbound_order_id:order.inbound_order_id,dock_location_id:f.dock.id});
  await business(page,auth,'CAP-IN-008',{receipt_id:receipt.receipt_id,line_no:1,qty:'6',quality_status:'QUARANTINE'});
  await page.goto('/app/inbound/putaway');
  await selectWarehouse(page,f.warehouseCode);
  const line=page.getByRole('row').filter({hasText:f.sku}).filter({hasText:'等待实检与放行'});
  await expect(line.getByRole('checkbox')).toBeDisabled();
  await line.locator('.ant-table-row-expand-icon').click();
  await page.getByRole('link',{name:'核对实际检验与放行'}).click();
  await page.getByRole('row').filter({hasText:f.sku}).getByRole('radio').check();
  await page.getByRole('button',{name:'放行（可指定数量）'}).click();
  const modal=page.locator('.ant-modal-content');
  await modal.locator('input').first().fill('4');
  await modal.getByLabel('质检结论').fill('逐件合格');
  await submitOperation(page,/部分放行 .*：已完成/);
  await page.getByRole('menuitem',{name:'上架作业'}).click();
  await expect(line.getByRole('checkbox')).toBeDisabled();
  const released=page.getByRole('row').filter({hasText:f.sku}).filter({hasText:'等待上架实绩'});
  await released.getByRole('checkbox').check();
  await page.getByRole('button',{name:'创建上架任务'}).click();
  await submitOperation(page,/从需求创建上架任务：已完成/);
  await expandRow(page,/PUT-/);
  await page.getByRole('button',{name:'确认执行',exact:true}).click();
  await modal.getByLabel('实做数量').fill('4');
  await searchPick(page,modal.locator('.ant-select-selector').first(),f.rack.code);
  await modal.getByLabel('执行证据（可选）').fill('现场核实');
  await submitOperation(page,/确认任务行 .*：已完成/);
  await page.getByRole('button',{name:/^过\s*账$/}).click();
  await submitOperation(page,/过账任务 .*：已完成/);
  expect(sql("select string_agg(r.state||':'||d.qty::int,',' order by d.id) from flow_run r join putaway_demand d on d.id=r.demand_id where d.receipt_id="+receipt.receipt_id)).toBe('done:4,waiting:2');
  await topic();
  await page.getByPlaceholder('填写保存或发布原因').fill('完成分流核实');
  await page.getByRole('button',{name:'预览停用'}).click();
  await expect(page.getByText(/原版本在办 1 笔/)).toBeVisible();
  await page.getByRole('button',{name:'确认停用'}).click();
  await expect(page.getByText(/最近版本 .*已停用/)).toBeVisible();
});
