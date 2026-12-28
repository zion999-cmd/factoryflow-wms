import { expect, test } from '@playwright/test';
import { execFileSync } from 'node:child_process';
import { mkdtempSync, writeFileSync, unlinkSync, rmdirSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { role, staff } from './support/staff';
import { reviewed } from './support/review';
import { switchUser, buildWarehouse, login, relogin, selectWarehouse,
  sql, business, submitOperation, token, stockOnShelf } from './support/console';

test('值守主管授权独立进程派工、重启后核实回执并暂停', async ({page})=>{
  test.setTimeout(150000);
  page.setDefaultTimeout(20000);
  await login(page);
  const suffix=Date.now().toString(36).slice(-6).toUpperCase();
  const f=await buildWarehouse(page,await token(page),suffix);
  await relogin(page);
  const auth=await token(page);
  await stockOnShelf(page,auth,f,'10');
  const server=new URL(page.url()).origin;
  const admin=async(path:string,data:Record<string,unknown>)=>{
    const r=await fetch(server+'/v1/admin/'+path,{method:'POST',headers:{authorization:'Bearer '+auth,
      'content-type':'application/json'},body:JSON.stringify(data)});
    expect(r.status,path).toBe(200);
    return r.json();
  };
  const dest=Number(sql("select id from location where warehouse_id="+f.warehouseId+
    " and code like 'C3Z"+suffix+"%' and id<>"+f.rack.id+" order by id limit 1"));
  await business(page,auth,'CAP-IE-001',{action:'create_rule',warehouse_id:f.warehouseId,
    owner_id:f.ownerId,product_id:f.productId,from_location_id:f.rack.id,to_location_id:dest,
    min_level:'2',target_level:'6',uom:'EA'});
  const manager='mgr'+suffix,worker='duty'+suffix;
  const base=['task.read','stock.read','task.write','alert.read','alert.scan','outbound.read','count.read'];
  const person='desk'+suffix;
  await role(page,auth,person,person,['stock.read','alert.read','alert.handle']);
  await staff(page,auth,person,person,{warehouses:[f.warehouseId],owners:[f.ownerId]});
  const scope={warehouse_id:f.warehouseId,owner_id:f.ownerId,kind:'short'};
  const people=await business(page,auth,'CAP-ALR-001',{...scope,action:'people',search:person});
  const recipient=(people.rows as {id:number}[])[0]!.id;
  const policy={...scope,product_id:f.productId,version:0,threshold:'15',severity:'high',recipient,enabled:true};
  const preview=await business(page,auth,'CAP-ALR-001',{...policy,action:'preview'});
  await business(page,auth,'CAP-ALR-002',{...policy,action:'publish',digest:preview.digest,note:'夜班预警'});
  await role(page,auth,manager,manager,[...base,'masterdata.read','schedule.read','schedule.manage','strategy.manage','alert.configure','count.write']);
  await staff(page,auth,manager,manager,{warehouses:[f.warehouseId],owners:[f.ownerId]});
  await role(page,auth,worker,worker,[...base,'schedule.run']);
  const {secret}=await admin('service-principals',{code:worker,kind:'service',display_name:'夜班服务'});
  await admin('principals/'+worker+'/scopes',{warehouse_ids:[f.warehouseId],owner_ids:[f.ownerId]});
  await reviewed(page,auth,'principals/'+worker+'/roles',{role_code:worker},worker,'grant');
  await switchUser(page,manager);
  await page.goto('/app/strategy');
  await selectWarehouse(page,f.warehouseCode);
  await page.locator('.ffwms-scope-bar .ant-select').last().click();
  await page.locator('.ant-select-dropdown:visible .ant-select-item-option').filter({hasText:'C3OWN'+suffix}).click();
  await page.getByRole('tab',{name:'运营值守'}).click();
  const pane=page.getByRole('tabpanel',{name:'运营值守'});
  for(const choice of [f.sku,worker]){
    await pane.locator('.ant-card .ant-select').nth(choice===worker?1:0).click();
    await page.locator('.ant-select-dropdown:visible .ant-select-item-option').filter({hasText:choice}).click();
  }
  await pane.getByRole('switch').click();
  await expect(pane.getByText(/每 60 分钟按建议自动下达任务/)).toBeVisible();
  await pane.getByText('发布值守').click();
  await page.locator('.ant-modal-content input').fill('夜班支持');
  await submitOperation(page,/发布值守：已完成/);
  await expect(pane.getByText('运行',{exact:true})).toBeVisible();
  const home=mkdtempSync(join(tmpdir(),'ff-duty-'));
  const file=join(home,'service');
  writeFileSync(file,secret,{mode:0o600});
  const run=(kind="replenish")=>execFileSync('../backend/.venv/bin/python',['../tools/wms-ops/duty_worker.py','--once','--warehouse',String(f.warehouseId),
    '--owner',String(f.ownerId),'--kind',kind],{encoding:'utf8',timeout:30000,
    env:{PATH:process.env.PATH,FFWMS_HOME:home,FFWMS_URL:server,FFWMS_DUTY_USER:worker,FFWMS_DUTY_SECRET_FILE:file}});
  try {
    expect(JSON.parse(run()).outcome).toBe('dispatched');
    expect(run().trim()).toBe('');
  await pane.getByText('刷新排程').click();
  await expect(pane.getByText('待执行',{exact:false})).toHaveCount(0);
  await pane.locator('.ant-table-row-expand-icon').first().click();
  await expect(pane.getByText(/已派工.*任务/)).toBeVisible();
  expect(sql('select count(*) from warehouse_task where warehouse_id='+f.warehouseId+" and params->>'rule_id' is not null")).toBe('1');
  expect(Number(sql('select sum(on_hand) from stock_balance where location_id='+f.rack.id))).toBe(10);
  await pane.getByText('暂停值守').click();
  await page.locator('.ant-modal-content input').fill('白班接管');
  await submitOperation(page,/暂停值守：已完成/);
  await expect(pane.getByText('已暂停')).toBeVisible();
  await pane.locator('.ant-select').first().click();
  await page.locator('.ant-select-dropdown:visible .ant-select-item-option').filter({hasText:'安全库存不足'}).click();
  await expect(pane.getByText('发布或变更风险巡检')).toBeVisible();
  await expect(pane.getByRole('switch')).toHaveCount(0);
  for(const choice of [f.sku,worker]){
    await pane.locator('.ant-card .ant-select').nth(choice===worker?1:0).click();
    await page.locator('.ant-select-dropdown:visible .ant-select-item-option').filter({hasText:choice}).click();
  }
  await pane.getByText('发布值守').click();
  await page.locator('.ant-modal-content input').fill('安全库存巡检');
  await submitOperation(page,/发布值守：已完成/);
  expect(JSON.parse(run('risk.short')).outcome).toBe('scanned');
  await pane.getByText('刷新排程').click();
  await expect(pane.getByText('待执行',{exact:false})).toHaveCount(0);
  await pane.locator('.ant-table-row-expand-icon').first().click();
  await expect(pane.getByText(/已巡检.*匹配 1，新增 1/)).toBeVisible();
  expect(sql('select count(*) from business_alert a join alert_rule r on r.id=a.rule_id where r.warehouse_id='+f.warehouseId)).toBe('1');
  await pane.locator('.ant-select').first().click();
  await page.locator('.ant-select-dropdown:visible .ant-select-item-option').filter({hasText:'周期与短拣盘点'}).click();
  await expect(pane.getByText('周期与事件盘点规则')).toBeVisible();
  for(const choice of [f.rack.code,worker]){
    await pane.locator('.ant-card .ant-select').nth(choice===worker?1:0).click();
    await page.locator('.ant-select-dropdown:visible .ant-select-item-option').filter({hasText:choice}).first().click();
  }
  await pane.getByText('发布值守').click();
  await page.locator('.ant-modal-content input').fill('周期巡检');
  await submitOperation(page,/发布值守：已完成/);
  expect(JSON.parse(run('cycle')).outcome).toBe('suggested');
  const frozen=()=>Number(sql('select sum(held) from stock_balance where location_id='+f.rack.id));
  expect(frozen()).toBe(0);
  await pane.getByText('刷新排程').click();
  await pane.getByText('核实并开盘').click();
  const modal=page.locator('.ant-modal-content');
  await modal.getByLabel('盘点单号').fill('CYCLE-'+suffix);
  await modal.getByLabel('操作依据').fill('夜班核实');
  await submitOperation(page,/确认整位盘点：已完成/);
  await expect(pane.getByText(new RegExp('已开盘.*CYCLE-'+suffix))).toBeVisible();
  expect(frozen()).toBe(10);
  } finally {unlinkSync(file);rmdirSync(home);}
});
