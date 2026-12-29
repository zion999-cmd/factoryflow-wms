import { expect, test } from '@playwright/test';
import { buildWarehouse, business, login, relogin, searchPick, selectWarehouse, sql,
  submitOperation, token } from './support/console';

test('企业分类、按货主选择伙伴、分离外部参考并追溯原单',async({page})=>{
  test.setTimeout(180_000);
  page.setDefaultTimeout(18_000);
  await login(page);
  const suffix=Date.now().toString(36).slice(-6).toUpperCase();
  const f=await buildWarehouse(page,await token(page),suffix);
  await relogin(page);
  const auth=await token(page);
  const code='STEEL'+suffix;
  await business(page,auth,'CAP-CFG-002',{action:'create',group:'partner.category',code,name:'钢材合作企业'});
  await business(page,auth,'CAP-CFG-007',{action:'create',code,name:'南方钢材',
    roles:['SUPPLIER','CUSTOMER'],linked_owner_ids:[f.ownerId]});
  const open=async()=>{
    await page.goto('/app/config/partners');
    await page.getByPlaceholder('搜索代码或名称').fill(code);
    return page.getByRole('row').filter({hasText:code});
  };
  const row=await open();
  await row.getByRole('button',{name:/编\s*辑/}).click();
  const dialog=page.getByRole('dialog');
  await dialog.locator('.ant-select-selector').filter({hasText:'选择企业分类'}).click();
  await page.locator('.ant-select-item-option:visible').filter({hasText:code}).click();
  await submitOperation(page,/保存伙伴：已完成/);
  await expect(row).toContainText('钢材合作企业');
  for (const [path,title,role,prefix,table,ref] of [
    ['inbound','入库单','供应商','IN','inbound_order','supplier_ref'],
    ['outbound','出库单','客户','OUT','outbound_order','customer_ref'],
  ] as const) {
    await page.goto('/app/'+path);
    await selectWarehouse(page,f.warehouseCode);
    await page.getByRole('button',{name:'新建'+title}).click();
    await dialog.getByLabel(title+'号').fill(prefix+suffix);
    await searchPick(page,dialog.locator('.ant-select-selector').first(),'C3OWN'+suffix);
    await dialog.getByRole('button',{name:'选择'+role}).click();
    const picker=page.getByRole('dialog',{name:'选择'+role});
    await picker.getByPlaceholder('搜索'+role+'代码或名称').fill(code);
    await picker.getByRole('row').filter({hasText:code}).getByRole('button',{name:/选\s*用/}).click();
    await expect(picker).toHaveCount(0);
    await expect(dialog).toContainText('钢材合作企业');
    await dialog.getByLabel(role+'参考（可选）').fill('EXT'+suffix);
    await searchPick(page,dialog.locator('.ant-select-selector').nth(path==='inbound'?1:2),f.sku);
    await dialog.getByPlaceholder('数量',{exact:true}).fill('8');
    await submitOperation(page,new RegExp('新建'+title+'：已完成'));
    const entry=page.getByRole('row').filter({hasText:prefix+suffix});
    await expect(entry).toContainText('南方钢材');
    await expect(entry).toContainText('EXT'+suffix);
    expect(sql(`select p.code || '/' || o.${ref} || '/' || (o.partner_snapshot->'classification'->>'version')
      from ${table} o join partner p on p.id=o.partner_id where o.order_no='${prefix+suffix}'`))
      .toBe(code+'/EXT'+suffix+'/1');
  }
  await (await open()).getByRole('button',{name:'关联原单'}).click();
  const drawer=page.locator('.ant-drawer-content');
  await expect(drawer).toContainText('IN'+suffix);
  await expect(drawer).toContainText('OUT'+suffix);
  await expect(drawer.getByRole('row').filter({hasText:'OUT'+suffix})).toContainText('待分配');
  await expect(drawer).not.toContainText('已开箱');
  await expect(drawer.getByText(/钢材合作企业/)).toHaveCount(2);
  if(process.env.FFWMS_EVIDENCE) await page.screenshot({
    path:'../docs/evidence/'+process.env.FFWMS_EVIDENCE+'/partner-orders.png'});
});
