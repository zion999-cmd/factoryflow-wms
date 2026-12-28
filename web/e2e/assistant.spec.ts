import { reviewed, signInAs } from './support/review';
import { expect, test } from '@playwright/test';
import { login, switchUser, APPROVER, ADMIN, PASSWORD, sql, token } from './support/console';

test('助手会话跨页、最小化、跨设备与换人隔离', async ({page,browser})=>{
  test.setTimeout(240000);
  await login(page);
  const name='交班'+Date.now();
  const show=async()=>page.locator('.assistantEntry').click();
  await show();
  const panel=page.locator('.assistantBox');
  // Hold only delivery of the real response. An edit here used to disappear upon switching.
  let signal!:()=>void, release!:()=>void;
  const ready=new Promise<void>(resolve=>{signal=resolve;});
  const deliver=new Promise<void>(resolve=>{release=resolve;});
  const url='**/v1/copilot/threads';
  await page.route(url,async route=>{
    if(route.request().method()!=='POST') return route.continue();
    const response=await route.fetch();
    signal();
    await deliver;
    await route.fulfill({response});
  });
  try {
    await panel.getByRole('button').filter({hasText:'新会话'}).click();
    await ready;
    await expect(panel.getByLabel('输入业务目标')).toBeDisabled();
  } finally { release(); }
  await expect(panel.getByLabel('会话改名')).toBeEnabled();
  await page.unroute(url);
  await panel.getByLabel('会话改名').click();
  await panel.getByLabel('会话名称').fill(name);
  await panel.getByRole('button',{name:/保\s*存/}).click();
  await expect(panel.locator('option:checked')).toHaveText(name);
  await panel.getByLabel('全屏助手').click();
  await expect(panel).toHaveClass(/full/);
  await panel.getByLabel('输入业务目标').fill('请调用 CAP_WEB_003 工具查询库存，参数为空对象。只调用一次再报告结果。');
  await panel.getByLabel('发送目标').click();
  await expect(panel.locator('.assistantGoal')).toHaveCount(1);
  await panel.getByLabel('最小化助手').click();
  await page.goto('/app/pda');
  await show();
  const real=!!process.env.FFWMS_AI_MODEL;
  if(real) {
    await expect(panel.locator('.step.tool').first()).toContainText('库存查询',{timeout:160000});
    await expect(panel.getByText('本轮分析结束')).toBeVisible({timeout:160000});
  } else {
    await expect(panel.getByText(/未配置模型服务/)).toBeVisible();
    await expect(panel.getByText('本轮分析结束')).toHaveCount(0);
  }
  const phone=await browser.newPage({viewport:{width:390,height:844}});
  try {
    await login(phone);
    await phone.locator('.assistantEntry').click();
    await expect(phone.locator('.assistantBox option:checked')).toHaveText(name);
    await expect(phone.locator('.assistantGoal')).toHaveCount(1);
    expect(await phone.locator('.assistantBox').evaluate(e=>e.scrollWidth<=e.clientWidth)).toBe(true);
  } finally {await phone.close();}
  await panel.getByLabel('最小化助手').click();
  await switchUser(page,APPROVER);
  await show();
  await expect(panel.getByText(/可查询库存/)).toBeVisible();
  await expect(panel.locator('option').filter({hasText:name})).toHaveCount(0);
});

test('手机核对有序计划，一次确认后能分步回读真实业务结果',async({page})=>{
  await login(page);
  const tag=Date.now().toString(36).toUpperCase();
  const auth=await token(page);
  const wh='PHONE'+tag;
  const response=await page.request.post('/v1/copilot/plans',{
    headers:{authorization:'Bearer '+auth},
    data:{goal:'新增试制仓和原料区',client_ref:'phone'+tag,template:'propose_steps',arguments:{
      steps:[
        {key:'CAP-MD-012',payload:{entity:'warehouse',action:'create',name:'试制仓',code:wh}},
        {key:'CAP-MD-012',payload:{entity:'zone',action:'create',name:'原料区',code:'Z'+tag,
          warehouse_id:{from_step:1,path:'id'}}},
      ],
    }},
  });
  expect(response.status()).toBe(200);
  expect((await response.json()).state).toBe('waiting_confirmation');
  await page.setViewportSize({width:390,height:844});
  await page.locator('.assistantEntry').click();
  const panel=page.locator('.assistantBox');
  await expect(panel.getByText('引用步骤')).toBeVisible();
  await expect(panel.getByText('技术详情',{exact:true}).first()).toBeVisible();
  const technical=panel.locator('.proposal pre').first();
  await expect(technical).not.toBeVisible();
  await panel.getByText('技术详情',{exact:true}).first().click();
  await expect(technical).toBeVisible();
  await expect(technical).toContainText('warehouse');
  await panel.getByText('技术详情',{exact:true}).first().click();
  await expect(panel.getByText(/已在授权范围核对/)).toBeVisible();
  await expect(panel.locator('.proposal')).toContainText(wh);
  const count=()=>Number(sql("select count(*) from zone z join warehouse w on w.id=z.warehouse_id where w.code='"+wh+"'"));
  expect(count()).toBe(0);
  await panel.getByRole('button',{name:'确认执行整份计划'}).click();
  await expect(panel.getByText('计划回执 2 / 2')).toBeVisible();
  expect(count()).toBe(1);
  await panel.getByRole('button',{name:'查看原始回执'}).last().click();
  await expect(panel.getByText('收起回执')).toBeVisible();
  await page.reload();
  await page.locator('.assistantEntry').click();
  await expect(panel.getByText('计划回执 2 / 2')).toBeVisible();
  await expect(panel.getByText('确认执行整份计划')).toHaveCount(0);
});

test('委托人只能确认所见计划，必须由原代理继续办理',async({page})=>{
  await login(page);
  const tag=Date.now().toString(36).toUpperCase();
  const who='assistant'+tag;
  const manager=await token(page);
  async function post(path:string,data:Record<string,unknown>,bearer=manager) {
    const res=await page.request.post('/v1/'+path,{
      headers:bearer?{authorization:'Bearer '+bearer}:{},data,
    });
    expect(res.ok()).toBeTruthy();
    return res.json();
  }
  await post('admin/roles',{code:who,name:who,permissions:['masterdata.write','*.global']});
  await post('admin/principals',{code:who,kind:'agent',password:PASSWORD,delegator_code:ADMIN});
  const issuer=await signInAs(page,'e2e-issuer');
  await reviewed(page,issuer,'principals/'+who+'/roles',{role_code:who},who,'grant');
  await reviewed(page,issuer,'delegations',{agent_code:who,delegator_code:ADMIN,purpose:'测试计划确认边界'},who,'delegate');
  const agent=(await post('auth/login',{code:who,password:PASSWORD},'')).access_token;
  const wh='AG'+tag;
  const job=await post('copilot/plans',{goal:'建立备件仓',client_ref:tag,template:'propose_steps',
    arguments:{steps:[{key:'CAP-MD-012',payload:{entity:'warehouse',action:'create',name:'备件仓',code:wh}}]}},agent);
  expect(job.state).toBe('waiting_confirmation');
  const count=()=>Number(sql("select count(*) from warehouse where code='"+wh+"'"));
  await page.locator('.assistantEntry').click();
  const panel=page.locator('.assistantBox');
  await expect(panel).toContainText('委托计划 · '+who);
  await expect(panel.locator('.proposal').first()).toContainText(wh);
  const release=page.waitForResponse(r=>r.url().endsWith('/copilot/reviews/'+job.id));
  await panel.getByRole('button',{name:'确认并交还原代理'}).click();
  const ack=await (await release).json();
  expect(ack.state).toBe('stopped');
  expect(count()).toBe(0);
  await post('copilot/jobs/'+job.id+'/resume',{revision:ack.revision},agent);
  await expect.poll(count).toBe(1);
  expect(sql("select count(*) from audit_event where action='copilot.review' and entity_id='"+job.id+"'")).toBe('1');
});
