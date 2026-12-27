import { test, expect } from '@playwright/test';
import { activate, submitOperation, buildWarehouse, business, login, relogin, stockOnShelf, token, sql } from './support/console';

test('手机键盘扫码、重扫、断线与平板接续盘点', async ({ page, context }) => {
  test.setTimeout(180000);
  await login(page);
  const key = Date.now().toString(36).toUpperCase();
  const auth = await token(page);
  const f = await buildWarehouse(page, auth, key);
  await stockOnShelf(page, auth, f, '8', 'RF');
  await relogin(page);
  await page.setViewportSize({width:390,height:844});
  await page.goto('/app/pda');
  await activate(page.getByRole('link',{name:'扫描查库存'}));
  await page.locator('.fieldScope .ant-select').first().click();
  await page.keyboard.type(f.warehouseCode);
  await page.locator('.ant-select-dropdown:visible .ant-select-item-option').filter({hasText:f.warehouseCode}).first().click();
  await page.locator('main .ant-select').first().click();
  await page.locator('.ant-select-dropdown:visible .ant-select-item-option').filter({hasText:'库位'}).click();
  const scan = page.getByLabel('扫描或输入库位编码');
  const before = sql('select count(*) from stock_ledger');
  for (let i=0;i<2;i++) {
    await scan.focus();
    await page.keyboard.type(f.rack.code);
    await page.keyboard.press('Enter');
    await expect(page.locator('article').filter({hasText:f.sku})).toContainText(/在库 8(\.0+)? EA/);
  }
  expect(await page.evaluate(() => document.body.scrollWidth <= window.innerWidth)).toBeTruthy();
  await context.setOffline(true);
  await expect(page.getByText(/网络已断开/)).toBeVisible();
  await expect(page.locator('article')).toHaveCount(0);
  await context.setOffline(false);
  await expect(page.getByLabel('扫描或输入容器编码')).toBeVisible();
  expect(sql('select count(*) from stock_ledger')).toBe(before);
  await page.setViewportSize({width:820,height:1180});
  await page.getByText('返回作业台',{exact:false}).click();
  await activate(page.getByRole('link',{name:'盘点作业'}));
  await expect(page.getByRole('heading').first()).toBeVisible();
  await page.getByText('返回作业台',{exact:false}).click();
  await activate(page.getByRole('link',{name:'我的任务'}));
  await expect(page.getByRole('button',{name:'分派给我'})).toBeVisible();
});
test('现场拣货拒绝错码，两次扫码只形成一次执行，已提交丢响应后查证', async ({page}) => {
  test.setTimeout(180000);
  await login(page);
  const key = Date.now().toString(36).toUpperCase();
  const auth = await token(page);
  const f = await buildWarehouse(page,auth,key);
  await stockOnShelf(page,auth,f,'7','SCAN');
  await relogin(page);
  const account = await token(page);
  const act = (cap:string, body:Record<string,unknown>) => business(page,account,cap,body);
  const {order_id} = await act('CAP-OUT-001', {
    warehouse_id:f.warehouseId,owner_id:f.ownerId,order_no:'RF'+key,staging_location_id:f.staging.id,
    lines:[{product_id:f.productId,qty:'3'}],
  });
  await act('CAP-OUT-002',{order_id});
  await act('CAP-OUT-003',{order_id});
  const {task_id,task_no} = await act('CAP-WEB-014',{order_id,staging_location_id:f.staging.id});
  await act('CAP-TASK-008',{task_id,assignee:'admin'});
  await page.setViewportSize({width:390,height:844});
  await page.goto('/app/pda/tasks');
  await page.locator('.fieldScope .ant-select').first().click();
  await page.keyboard.type(f.warehouseCode);
  await page.locator('.ant-select-dropdown:visible .ant-select-item-option').filter({hasText:f.warehouseCode}).first().click();
  const row=page.locator('article').filter({hasText:String(task_no)});
  await expect(row).toBeVisible();
  const scan=row.getByLabel('扫描实物编码');
  await scan.fill('WRONG');await scan.press('Enter');
  await expect(row.getByText(/条码与本行不符/)).toBeVisible();
  for(let i=0;i<2;i++){ await scan.fill(f.sku);await scan.press('Enter'); }
  const move = 'select count(*) from stock_ledger where product_id='+f.productId;
  const before = Number(sql(move));
  await row.getByLabel('实际数量').fill('3');
  expect(Number(sql(move))).toBe(before);
  await page.route('**/v1/capabilities/CAP-OUT-004',async route=>{
    const response=await route.fetch();
    expect(response.status()).toBe(200);
    await route.abort('failed');
  },{times:1});
  await activate(row.getByRole('button',{name:'确认本行拣货'}));
  await expect(page.getByText(/未收到响应/)).toBeVisible();
  await page.getByRole('button',{name:'查询结果'}).first().click();
  await expect(page.getByText(/未收到响应/)).toHaveCount(0);
  await expect(row.getByRole('button',{name:'拣货过账'})).toBeVisible();
  expect(sql('select state from warehouse_task where id='+Number(task_id))).toBe('confirmed');
  expect(Number(sql(move))).toBe(before);
  await activate(row.getByRole('button',{name:'拣货过账'}));
  await submitOperation(page,/拣货过账 .*：已完成/);
  await expect(row).toHaveCount(0);
  expect(Number(sql(move))).toBe(before+2);
  expect(sql("select count(*) from task_evidence where kind='scan' and value='"+f.sku+"'")).toBe('1');
  expect(sql('select state from warehouse_task where id='+Number(task_id))).toBe('posted');
});

test('现场上架扫描实际库位，确认、过账分别核对',async({page})=>{
  await login(page);
  const key=Date.now().toString(36).toUpperCase();
  const f=await buildWarehouse(page,await token(page),key);
  await relogin(page);
  const auth=await token(page);
  const act=(cap:string,body:Record<string,unknown>)=>business(page,auth,cap,body);
  const order=await act('CAP-IN-006',{warehouse_id:f.warehouseId,owner_id:f.ownerId,order_no:'IP'+key,
    dispatch:true,lines:[{product_id:f.productId,expected_qty:'5',uom:'EA'}]});
  const receipt=await act('CAP-IN-007',{inbound_order_id:order.inbound_order_id,
    receipt_no:'RC'+key,dock_location_id:f.dock.id});
  await act('CAP-IN-008',{receipt_id:receipt.receipt_id,line_no:1,qty:'5'});
  await act('CAP-PA-004',{warehouse_id:f.warehouseId});
  const condition=' from warehouse_task where warehouse_id='+f.warehouseId+" and kind='putaway'";
  const id=Number(sql('select id'+condition));
  const task=sql('select task_no'+condition);
  await act('CAP-TASK-008',{task_id:id,assignee:'admin'});
  await page.setViewportSize({width:390,height:844});
  await page.goto('/app/pda/tasks');
  await page.locator('.fieldScope .ant-select').first().click();
  await page.keyboard.type(f.warehouseCode);
  await page.locator('.ant-select-dropdown:visible .ant-select-item-option').filter({hasText:f.warehouseCode}).first().click();
  const queue=page.getByLabel('扫描任务号');
  await queue.fill(task);await queue.press('Enter');
  const row=page.locator('article').filter({hasText:task});
  const target=row.getByLabel('扫描目标库位');
  await target.fill('NO-SUCH-BIN');await target.press('Enter');
  await row.getByLabel('实际数量').fill('5');
  const confirm=row.getByRole('button',{name:'确认本行实作'});
  await activate(confirm);
  await expect(row.getByText('请核对唯一的实际目标位。')).toBeVisible();
  await target.fill(f.rack.code);await target.press('Enter');
  await activate(confirm);
  await expect(row).toContainText('已确认 1/1 行');
  const qty=(loc:number)=>Number(sql('select coalesce(sum(on_hand),0) from stock_balance where product_id='+f.productId+' and location_id='+loc));
  expect(qty(f.dock.id)).toBe(5);
  expect(qty(f.rack.id)).toBe(0);
  await activate(row.getByRole('button',{name:/^过\s*账$/}));
  await submitOperation(page,/过账任务 .*：已完成/);
  expect(qty(f.rack.id)).toBe(5);
  expect(qty(f.dock.id)).toBe(0);
  expect(sql('select state'+condition)).toBe('posted');
});
