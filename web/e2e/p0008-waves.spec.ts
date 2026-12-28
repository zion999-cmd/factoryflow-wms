import {expect, test} from '@playwright/test';
import {business, buildWarehouse, login, relogin, selectWarehouse, sql, stockOnShelf, submitOperation, token} from './support/console';

test('接班查找已下达波次，取消原派工再编组', async ({page}) => {
  await login(page);
  const suffix=Date.now().toString(36).slice(-6).toUpperCase();
  const auth=await token(page);
  const f=await buildWarehouse(page,auth,suffix);
  await stockOnShelf(page,auth,f,'8','W');
  await relogin(page);
  const user=await token(page);
  const site={owner_id:f.ownerId,warehouse_id:f.warehouseId};
  const order='D'+suffix, number='B'+suffix;
  await business(page,user,'CAP-OUT-001',{...site,order_no:order,staging_location_id:f.staging.id,
    lines:[{product_id:f.productId,qty:'3',uom:'EA'}]});
  await business(page,user,'CAP-OUT-014',{...site,action:'auto_group',wave_no:number});
  await page.goto('/app/strategy');
  const find = async () => {
    await selectWarehouse(page,f.warehouseCode);
    await page.getByRole('tab',{name:'波次与分区拣选'}).click();
    await page.getByPlaceholder('波次号',{exact:true}).fill(number);
    await page.getByRole('button',{name:number,exact:true}).click();
    await expect(page.getByText('当前波次 '+number)).toBeVisible();
    await expect(page.getByText(order,{exact:true}).first()).toBeVisible();
  };
  await find();
  const id=Number(sql("select id from wave where wave_no='"+number+"'"));
  expect(id).toBeGreaterThan(0);
  await business(page,user,'CAP-OUT-014',{action:'release',wave_id:id,staging_location_id:f.staging.id});
  await page.reload();
  await find();
  await expect(page.getByText('PICK-'+order,{exact:true}).first()).toBeVisible();
  const qty=()=>Number(sql("select allocated_qty from outbound_line l join outbound_order o on o.id=l.order_id where o.order_no='"+order+"'"));
  expect(qty()).toBe(3);
  await page.getByRole('button',{name:'取消波次'}).click();
  await page.getByLabel('取消原因').fill('分班交接重新编组');
  await submitOperation(page,/取消波次：已完成/);
  await expect(page.getByRole('button',{name:'取消波次'})).toHaveCount(0);
  expect(qty()).toBe(0);
  await page.getByRole('button',{name:'自动分组'}).click();
  await page.getByLabel('新波次号').fill('R'+suffix);
  await submitOperation(page,/自动分组：已完成/);
  await expect(page.getByText('当前波次 R'+suffix)).toBeVisible();
  await expect(page.getByText(order,{exact:true})).toBeVisible();
  await expect(page.getByRole('button',{name:/^释\s*放$/})).toBeVisible();
});
