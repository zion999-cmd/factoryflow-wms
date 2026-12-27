import { expect, test } from '@playwright/test';
import { login, switchUser, APPROVER } from './support/console';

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
