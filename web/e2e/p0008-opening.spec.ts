import { expect, test } from '@playwright/test';
import { role, staff } from './support/staff';
import { APPROVER, buildWarehouse, login, relogin, selectOwner, selectWarehouse, sql, submitOperation, switchUser, token } from './support/console';

test('旧仓两表交叉核对，独立复核后建立真实期初和冻结', async ({page,browser}) => {
  test.setTimeout(150_000);
  await login(page);
  const tag=Date.now().toString(36).slice(-6).toUpperCase();
  const f=await buildWarehouse(page,await token(page),tag);
  await relogin(page);
  const admin=await token(page);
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
  const independent=await browser.newContext();
  const count=()=>sql("select count(*) from stock_ledger where warehouse_id="+f.warehouseId);
  try {
    const review=await independent.newPage();
    await login(review,APPROVER);
    await review.getByRole('menuitem',{name:'审批中心'}).click();
    await review.getByRole('row').filter({hasText:'期初建账'}).first().getByRole('button').click();
    const drawer=review.locator('.ant-drawer-content');
    await expect(drawer).toContainText('停写凭证'+tag);
    await expect(drawer).toContainText('冻结单01');
    await expect(drawer).toContainText(f.sku);
    await drawer.getByRole('button',{name:/批\s*准/}).click();
    await expect.poll(()=>sql("select status from approval_request where capability_id='CAP-OPEN-002' and warehouse_id="+f.warehouseId)).toBe('approved');
    expect(count()).toBe('0');
    await page.getByRole('button',{name:'刷新期初申请与回执'}).click();
    await page.getByRole('button',{name:'核清并建账'}).click();
    await page.locator('.ant-modal-content input').fill('实际确认'+tag);
    await submitOperation(page,/确认期初建账：已完成/);
    await expect(page.getByText(/期初已建账/)).toBeVisible();
    await page.reload();
    // The current session restores its scope. Explicitly clear it to test the guard.
    const owner = page.locator('.ffwms-scope-bar .ant-select').last();
    await expect(owner).toContainText('C3OWN' + tag);
    await expect(page.getByText(/期初已建账/)).toBeVisible();
    await owner.hover();
    await owner.locator('.ant-select-clear').click();
    await expect(page.getByText('建账前请选择一个仓库和一个货主。')).toBeVisible();
    await expect(page.getByText('原始过账流水')).toHaveCount(0);
    await selectWarehouse(page,f.warehouseCode);
    await selectOwner(page, 'C3OWN' + tag);
    await expect(page.getByText(/期初已建账/)).toBeVisible();
    await expect(page.getByText('原始过账流水')).toBeVisible();
    expect(count()).toBe('1');
    expect(sql("select on_hand::int||'/'||held::int||'/'||reserved::int from stock_balance where warehouse_id="+f.warehouseId)).toBe('10/2/0');
  }finally{await independent.close();}
});
