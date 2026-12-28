import { expect, test } from '@playwright/test';
import { login, token } from './support/console';

test('恢复请求中断不丢失会话，重试服务端核实，已退出则清除', async ({page})=>{
  await login(page);
  const me='**/v1/auth/me';
  await page.route(me,route=>route.abort('aborted'));
  await page.reload();
  await expect(page.getByText('暂时无法核实登录状态')).toBeVisible();
  await expect(page.getByRole('heading',{name:'运营工作台'})).toHaveCount(0);
  await page.unroute(me);
  await page.getByRole('button',{name:'重新核实'}).click();
  await expect(page.getByRole('heading',{name:'运营工作台'})).toBeVisible();
  const r=await page.request.post('/v1/auth/logout',{headers:{authorization:'Bearer '+await token(page)},data:{}});
  expect(r.ok()).toBeTruthy();
  await page.reload();
  await expect(page.getByLabel('账号')).toBeVisible();
  expect(Boolean(await token(page))).toBe(false);
});
