import { test, expect, type Locator } from '@playwright/test';
import { execFileSync } from 'node:child_process';
import { activate, buildWarehouse, login, relogin, selectWarehouse, sql, stockOnShelf, token } from './support/console';

// Render the Designer SVG itself. Do not re-encode the expected value for the reader.
async function decode(svg:Locator) {
  const bytes=await svg.evaluate(async node=>{
    const data=new globalThis.XMLSerializer().serializeToString(node);
    const img=new globalThis.Image();
    img.src='data:image/svg+xml;charset=utf-8,'+encodeURIComponent(data);
    await img.decode();
    const canvas=document.createElement('canvas');
    canvas.width=img.naturalWidth*4;
    canvas.height=img.naturalHeight*4;
    canvas.getContext('2d')!.drawImage(img,0,0,canvas.width,canvas.height);
    return canvas.toDataURL('image/png').split(',')[1]!;
  });
  return execFileSync('../backend/.venv/bin/python',['-c',
    'import zxingcpp, sys, io; from PIL import Image; result, = zxingcpp.read_barcodes(Image.open(io.BytesIO(sys.stdin.buffer.read()))); print(result.text)'],
    {input:Buffer.from(bytes,'base64'),encoding:'utf8'}).trim();
}

test('发布带仓条码，解码实际设计器标签并在手机精确查库存',async({page})=>{
  test.setTimeout(150000);
  await login(page);
  const suffix=Date.now().toString(36).slice(-6).toUpperCase();
  const auth=await token(page);
  const f=await buildWarehouse(page,auth,suffix);
  await stockOnShelf(page,auth,f,'8','BAR');
  const before=sql('select count(*) from stock_ledger');
  await relogin(page);
  await page.goto('/app/config');
  await selectWarehouse(page,f.warehouseCode);
  await page.locator('.ant-segmented').getByText('企业集成').click();
  await page.getByRole('link',{name:/使用流程制造模板/}).click();
  await page.getByText('带仓库标识',{exact:true}).click();
  await page.getByPlaceholder('实施档案变更理由').fill('按仓库区分重复库位码');
  await page.getByRole('button',{name:'预览实施档案'}).click();
  await expect(page.getByText(/扫码内容示例/)).toContainText('FF1:location:'+f.warehouseCode);
  const version=()=>sql("select coalesce(max(version),0) from strategy_config where code='onboarding.profile' and warehouse_id="+f.warehouseId);
  expect(version()).toBe('0');
  await page.getByRole('button',{name:'确认发布实施档案'}).click();
  await expect(page.getByText(/当前生效 · 第 1 版/)).toContainText('企业集成 · 带仓库标识');
  expect(version()).toBe('1');
  const card=page.locator('.ant-card').filter({hasText:'档案发布记录'}).last();
  if(process.env.FFWMS_EVIDENCE) await card.screenshot({path:'../docs/evidence/'+process.env.FFWMS_EVIDENCE+'/site-profile.png'});
  await page.getByRole('menuitem',{name:'仓库设计器'}).click();
  await page.locator('#designer-tree').getByText('货架 C3Z'+suffix+'-A01-R01').first().click();
  await page.getByRole('tab',{name:'库位标签'}).click();
  await page.getByRole('button',{name:'当前货架整批'}).click();
  const batch=page.locator('.ant-tabs-tabpane-active');
  await expect(batch.getByText(/带仓库标识 · 档案第 1 版/)).toHaveCount(4);
  const label=batch.locator('svg').filter({hasText:f.rack.code}).first();
  const code=await decode(label);
  expect(code).toBe('FF1:location:'+f.warehouseCode+':'+f.rack.code);
  await page.setViewportSize({width:390,height:844});
  await page.goto('/app/pda');
  await activate(page.getByRole('link',{name:'扫描查库存'}));
  await page.locator('.fieldScope .ant-select').first().click();
  await page.keyboard.type(f.warehouseCode);
  await page.locator('.ant-select-dropdown:visible .ant-select-item-option').filter({hasText:f.warehouseCode}).first().click();
  await page.locator('main .ant-select').first().click();
  await page.locator('.ant-select-dropdown:visible .ant-select-item-option').filter({hasText:'库位'}).click();
  const scan=page.getByLabel('扫描或输入库位编码');
  await scan.fill(code.replace(f.warehouseCode,'OTHER'));
  await scan.press('Enter');
  await expect(page.getByText(/标签类型或仓库不匹配/)).toBeVisible();
  await expect(page.locator('article')).toHaveCount(0);
  await scan.fill(code);
  await scan.press('Enter');
  await expect(page.locator('article').filter({hasText:f.sku})).toContainText(/在库 8(\.0+)? EA/);
  expect(sql('select count(*) from stock_ledger')).toBe(before);
  if(process.env.FFWMS_EVIDENCE) await page.screenshot({path:'../docs/evidence/'+process.env.FFWMS_EVIDENCE+'/label-scan.png'});
});
