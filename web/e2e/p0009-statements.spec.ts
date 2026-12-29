import { expect,test } from '@playwright/test';
import { readFile } from 'node:fs/promises';
import { buildWarehouse, business, login, relogin, token, switchUser, sql, selectWarehouse, selectOwner } from './support/console';
import { role,staff } from './support/staff';

test('采购签收分批对账，导入人与独立复核岗按原始行核对并导出',async({page})=>{
  test.setTimeout(160_000);
  await login(page);
  const suffix=Date.now().toString(36).slice(-6).toUpperCase();
  const f=await buildWarehouse(page,await token(page),suffix);
  await relogin(page);
  const auth=await token(page);
  const code='METAL'+suffix;
  const party=await business(page,auth,'CAP-CFG-007',{action:'create',code,name:'钢材供应站',
    roles:['SUPPLIER'],linked_owner_ids:[f.ownerId]});
  const id=(party.row as {id:number}).id;
  const doc='STEEL'+suffix;
  const order=await business(page,auth,'CAP-IN-006',{order_no:doc,warehouse_id:f.warehouseId,owner_id:f.ownerId,
    partner:{id,version:1},dispatch:true,lines:[{product_id:f.productId,expected_qty:'10'}]});
  const receipt=await business(page,auth,'CAP-IN-007',{receipt_no:'RC'+suffix,inbound_order_id:order.inbound_order_id,dock_location_id:f.dock.id});
  for(const qty of ['2','5'])await business(page,auth,'CAP-IN-008',{receipt_id:receipt.receipt_id,line_no:1,qty});
  const access=['stock.read','report.statement','inbound.read','masterdata.read','return.read'];
  const maker='st'+suffix;
  const checker='rev'+suffix;
  for(const user of [maker,checker]){
    await role(page,auth,user,'钢材对账'+user,[...access,...(user===checker?['copilot.use']:[]),...(user===maker?['report.publish','report.import']:['report.verify'])]);
    await staff(page,auth,user,user,{warehouses:[f.warehouseId],owners:[f.ownerId]});
  }
  const tab=page.getByRole('tabpanel',{name:'企业对账'});
  async function enter(person:string){
    await switchUser(page,person);
    await page.goto('/app/reports');
    await selectWarehouse(page,f.warehouseCode);
    await selectOwner(page,'C3OWN'+suffix);
    await page.getByRole('tab',{name:'企业对账'}).click();
    await tab.getByRole('combobox',{name:'对账伙伴'}).click({force:true});
    await page.locator('.ant-select-dropdown:visible').getByText('钢材供应站 · '+code).click();
  }
  await enter(maker);
  const button=(name:string)=>tab.getByRole('button',{name,exact:true});
  await button('新建对账模板').click();
  await tab.getByPlaceholder('对账模板名称').fill('每日累计');
  await tab.getByText('双方共用物料编码').click();
  await tab.getByText('双方共用订单号及行号').click();
  await button('预览模板').click();
  await button('确认发布模板').click();
  await button('导入对账单').click();
  const csv=['唯一事件号,业务时间,业务类型,订单号,行号,物料,单位,数量',
    ...['2','5','10'].map((q,i)=>`ev${i},2020-10-11T09:34:00+08:00,${i===2?'原始订单':'收发实绩'},${doc},1,${f.sku},EA,${q}`)].join('\n');
  await tab.getByLabel('选择对账文件').setInputFiles({name:'钢材.csv',mimeType:'text/csv',buffer:Buffer.from(csv)});
  await button('预览差异').click();
  await expect(tab.getByText('相符 1')).toBeVisible();
  await button('确认导入并留存证据').click();
  await button('查看对账').click();
  await expect(button('确认核对一致')).toHaveCount(0);
  await enter(checker);
  await button('批次历史').click();
  await button('查看对账').click();
  await button('外部原始行').click();
  await expect(tab.getByText('ev2')).toBeVisible();
  if(process.env.FFWMS_AI_MODEL){
    await page.locator('.assistantEntry').click();
    const panel=page.locator('.assistantBox');
    await panel.getByLabel('输入业务目标').fill('解释当前对账批次的签收差异');
    await panel.getByLabel('发送目标').click();
    await expect(panel.getByText('已核实本次查询',{exact:false})).toBeVisible({timeout:90000});
    const details=panel.locator('.managementBrief');
    await expect(details.getByText(doc,{exact:true})).toBeVisible();
    await expect(details.getByText('相符',{exact:true})).toBeVisible();
    expect(sql(`select count(*) from statement_review r join statement_batch b on b.id=r.batch_id
      join statement_rule t on t.id=b.rule_id where t.warehouse_id=${f.warehouseId}`)).toBe('0');
    await panel.getByLabel('最小化助手').click();
  }
  await tab.getByPlaceholder('核实依据及处理意见').fill('核对签收 7，余 3');
  await button('确认核对一致').click();
  await expect(tab.getByText('已保存独立复核意见。')).toBeVisible();
  await button('查看对账').click();
  const download=page.waitForEvent('download');
  await button('导出整批 CSV').click();
  const contents=await readFile(await (await download).path(),'utf8');
  expect(contents).toContain('核对签收 7，余 3');
  expect(contents).toContain(f.sku);
  expect(Number(sql(`select sum(qty_change) from stock_ledger where warehouse_id=${f.warehouseId}`))).toBe(7);
  expect(sql(`select r.decision from statement_review r join statement_batch b on b.id=r.batch_id
    join statement_rule t on t.id=b.rule_id where t.warehouse_id=${f.warehouseId} and b.actor<>r.actor`)).toBe('confirmed');
});
