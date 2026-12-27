import { test, expect } from '@playwright/test';
import { submitOperation, buildWarehouse, business, login, relogin, stockOnShelf, token, sql } from './support/console';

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
  await page.getByRole('link',{name:'扫描查库存'}).click();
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
  await page.getByRole('link',{name:'盘点作业'}).click();
  await expect(page.getByRole('heading').first()).toBeVisible();
  await page.getByText('返回作业台',{exact:false}).click();
  await page.getByRole('link',{name:'我的任务'}).click();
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
  await row.getByRole('button',{name:'确认本行拣货'}).click();
  await expect(page.getByText(/未收到响应/)).toBeVisible();
  await page.getByRole('button',{name:'查询结果'}).first().click();
  await expect(page.getByText(/未收到响应/)).toHaveCount(0);
  await expect(row.getByRole('button',{name:'拣货过账'})).toBeVisible();
  expect(sql('select state from warehouse_task where id='+Number(task_id))).toBe('confirmed');
  expect(Number(sql(move))).toBe(before);
  await row.getByRole('button',{name:'拣货过账'}).click();
  await submitOperation(page,/拣货过账 .*：已完成/);
  await expect(row).toHaveCount(0);
  expect(Number(sql(move))).toBe(before+2);
  expect(sql("select count(*) from task_evidence where kind='scan' and value='"+f.sku+"'")).toBe('1');
  expect(sql('select state from warehouse_task where id='+Number(task_id))).toBe('posted');
});
