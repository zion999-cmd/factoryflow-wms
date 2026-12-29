import { expect, type Page } from '@playwright/test';
import { role, staff } from './staff';
import { buildWarehouse, login, relogin, selectOwner, selectWarehouse, switchUser, token, type Fixture } from './console';

export async function requestOpening(page:Page,configure?:(admin:string,tag:string,f:Fixture)=>Promise<void>){
  await login(page);
  const tag=Date.now().toString(36).slice(-6).toUpperCase();
  const f=await buildWarehouse(page,await token(page),tag);
  await relogin(page);
  const admin=await token(page);
  if(configure)await configure(admin,tag,f);
  const user='open'+tag;
  await role(page,admin,user,'切换岗'+tag,['stock.read','masterdata.read','opening.post','approval.read','count.write']);
  await staff(page,admin,user,user,{warehouses:[f.warehouseId],owners:[f.ownerId]});
  await switchUser(page,user);
  await page.goto('/app/config/onboarding');
  await selectWarehouse(page,f.warehouseCode);
  await selectOwner(page, 'C3OWN' + tag);
  const file=async (label:string,values:string[])=>{
    const link=page.getByRole('link',{name:'下载'+label+'模板'});
    await expect(link).toBeVisible();
    const header=decodeURIComponent((await link.getAttribute('href'))!.split(',')[1]!);
    expect(header.split('\t')).toHaveLength(values.length);
    await page.getByLabel(label+'文件').setInputFiles({name:label+'.tsv',mimeType:'text/tab-separated-values',
      buffer:Buffer.from(header+values.join('\t')+'\r\n')});
  };
  await file('库存明细',['001',f.rack.code,f.sku,'EA','10','2','0','L'+tag,'2099-10-01','','','可用','检验001','复查','甲班','冻结单01','','']);
  await file('旧账控制数',[f.sku,'EA','11','2','0']);
  for (const [label,value] of Object.entries({'旧系统':'既有工厂','截止快照号':tag,'截止时间（含时区）':'2025-12-01T18:00:00+08:00',
    '停写及增量核对凭证':'停写凭证'+tag,'恢复演练凭证':'演练01','交接清单号':'交接01'})) {
    await page.getByLabel(label,{exact:true}).fill(value);
  }
  await page.getByRole('checkbox',{name:/已核清其他/}).check();
  const preview=page.getByRole('button',{name:'预演期初建账'});
  await preview.click();
  await expect(page.getByText(/旧账控制数与明细不一致/)).toBeVisible();
  await expect(page.getByRole('button',{name:'提交期初独立审批'})).toHaveCount(0);
  await file('旧账控制数',[f.sku,'EA','10','2','0']);
  await preview.click();
  await page.getByRole('button',{name:'提交期初独立审批'}).click();
  await expect(page.getByText('期初申请已登记，等待独立审批。')).toBeVisible();
  return {f,tag};
}
