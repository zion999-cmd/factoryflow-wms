import { expect, test } from '@playwright/test';
import { buildWarehouse, login, relogin, selectWarehouse, sql, stockOnShelf,
  submitOperation, token } from './support/console';

test('新增仓储冻结分类、实物引用、核对库存保护和当时版本', async ({ page }) => {
  test.setTimeout(150_000);
  page.setDefaultTimeout(16_000);
  await login(page);
  const suffix = Date.now().toString(36).slice(-6).toUpperCase();
  const code='DRY'+suffix;
  const f=await buildWarehouse(page,await token(page),suffix);
  await relogin(page);
  await stockOnShelf(page,await token(page),f,'10');

  const option=(s:string)=>page.locator('.ant-select-dropdown:visible .ant-select-item-option').filter({hasText:s});
  const openReasons=async()=>{
    await page.goto('/app/config/definitions');
    await page.getByRole('tab',{name:'业务原因'}).click();
    await page.locator('.ant-select-selector').filter({hasText:'通用业务原因'}).click();
    await option('库存冻结原因').click();
  };
  await openReasons();
  await page.getByRole('button',{name:'新增分类'}).click();
  const dialog=page.getByRole('dialog');
  await dialog.getByPlaceholder('分类代码').fill(code);
  await dialog.getByPlaceholder('分类名称').fill('受潮待烘干');
  await submitOperation(page,/新增分类：已完成/);
  await page.goto('/app/inventory');
  await selectWarehouse(page,f.warehouseCode);
  const row=page.getByRole('row').filter({hasText:f.sku});
  await row.getByRole('button',{name:'人工冻结'}).click();
  await dialog.locator('.ant-form-item').filter({hasText:'冻结原因'}).locator('.ant-select-selector').click();
  await option('待核查').click();
  await dialog.getByLabel('冻结数量').fill('3');
  await dialog.locator('.ant-select-selector').filter({hasText:'选择企业分类'}).click();
  await option(code).click();
  await expect(dialog).toContainText('受潮待烘干 · '+code+' · 版本 1');
  await expect(option(code)).toHaveCount(0);
  await page.screenshot({path:'../docs/evidence/p0009/run/business-reason.png'});
  await submitOperation(page,/冻结库存：已完成/);
  expect(sql('select sum(on_hand)::int,sum(held)::int from stock_balance where product_id='+f.productId)).toBe('10|3');
  expect(sql(`select result->'business_reason'->>'name',result->'business_reason'->>'version'
    from api_command where capability_id='CAP-IE-002' and result->'business_reason'->>'code'='${code}'`))
    .toBe('受潮待烘干|1');
  await openReasons();
  await page.getByRole('row').filter({hasText:code}).getByRole('button',{name:'版本 1'}).click();
  await dialog.getByRole('button',{name:'查看本人使用记录'}).click();
  await expect(dialog).toContainText('本人在当前授权范围内使用 1 次');
  await expect(dialog).toContainText('受潮待烘干 · 版本 1');
});
