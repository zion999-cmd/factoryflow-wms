import {expect,test,type Page} from '@playwright/test';
import {login,relogin,business,token,selectWarehouse} from './support/console';

async function inspect(page:Page, file:string){
  await page.screenshot({path:'../docs/evidence/p0009/run/'+file+'.png'});
  expect(await page.evaluate(()=>document.documentElement.scrollWidth-window.innerWidth),file).toBeLessThanOrEqual(1);
}

test('岗位导航、长仓名、平板键盘及窄屏抽屉',async({page})=>{
  await page.setViewportSize({width:1440,height:900});
  await page.goto('/app/');
  await expect(page.getByLabel('密码')).toBeVisible();
  await inspect(page,'signin');
  await login(page);
  const auth=await token(page);
  const code='UX'+Date.now().toString(36).toUpperCase();
  const name='华东制造基地精密材料总装一车间南侧高位原料备料与入厂检验暂存仓';
  await business(page,auth,'CAP-MD-012',{entity:'warehouse',action:'create',code,name});
  await relogin(page);
  const bar=page.locator('.ffwms-scope-bar .ant-select').first();
  await bar.click();
  await page.keyboard.type(code);
  const option=page.locator('.ant-select-dropdown:visible .ant-select-item-option').filter({hasText:code});
  await expect(option).toBeVisible();
  await inspect(page,'scope-list');
  await option.click();
  await expect(page.locator('.ant-message-notice')).toContainText(name);
  await expect(bar).toContainText(name);
  await expect(page.locator('.ant-message-notice')).toHaveCount(0);
  await inspect(page,'shift');
  await page.getByLabel('收起导航').click();
  await page.keyboard.press('Control+k');
  const filter=page.getByLabel('查找功能');
  await expect(filter).toBeFocused();
  await filter.fill('业务事件中心');
  await filter.press('Enter');
  await expect(page.getByRole('tab',{name:'业务事件'})).toHaveAttribute('aria-selected','true');
  await page.setViewportSize({width:820,height:1024});
  await page.getByLabel('展开导航').click();
  await expect(page.getByRole('menuitem',{name:'库存管理'})).toBeVisible();
  await inspect(page,'pad-menu');
  await page.getByRole('menuitem',{name:'库存管理'}).click();
  await expect(page.getByRole('heading',{name:'库存管理'})).toBeVisible();
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await inspect(page,'pad-stock');
  await page.setViewportSize({width:390,height:844});
  await page.goto('/app/pda');
  await expect(page.getByRole('heading',{name:'今天的作业'})).toBeVisible();
  const control=await page.getByRole('link',{name:'异常上报'}).boundingBox();
  const assistant=await page.locator('.assistantEntry').boundingBox();
  expect(assistant&&control&&assistant.y+assistant.height<=control.y).toBeTruthy();
  await inspect(page,'field-home');
  await page.getByRole('link',{name:'扫描查库存'}).click();
  await selectWarehouse(page,code);
  const entry=page.getByLabel('扫描或输入容器编码');
  for(let i=1;i<=2;i++){
    const receipt=page.waitForResponse(r=>r.url().endsWith('/v1/capabilities/CAP-WEB-003')&&r.request().method()==='POST');
    await entry.fill('NO-HU-'+code);
    await entry.press('Enter');
    expect((await receipt).status()).toBe(200);
    await expect(page.getByRole('status').filter({hasText:'已读取'})).toContainText('已读取 '+i+' 次');
    await expect(page.getByText('当前授权范围未查到库存')).toBeVisible();
    await expect(entry).toBeFocused();
  }
  await inspect(page,'field-scan');
});
