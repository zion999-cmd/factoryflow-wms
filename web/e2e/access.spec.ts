import { expect, test } from '@playwright/test';
import { login, PASSWORD, switchUser, token } from './support/console';
import { role } from './support/staff';

test('平台管理员提出敏感授权，独立复核后由原人执行', async ({page})=>{
  test.setTimeout(100000);
  await login(page,'e2e-issuer');
  const auth=await token(page);
  const who='apply'+Date.now();
  const job='发运岗位'+who;
  await role(page,auth,who,job,['outbound.ship']);
  const create=await page.request.post('/v1/admin/principals',{
    headers:{authorization:'Bearer '+auth},data:{code:who,kind:'user',password:PASSWORD}});
  expect(create.status()).toBe(200);
  const row=page.getByRole('row').filter({hasText:who}).first();
  async function assign(status:number){
    await page.goto('/app/admin');
    const input=row.getByRole('combobox');
    await input.fill(job);
    const ack=page.waitForResponse(r=>r.url().endsWith('/principals/'+who+'/roles'));
    await page.locator('.ant-select-item-option-content').getByText(job,{exact:true}).or(
      page.locator('.ant-select-item-option-content').filter({hasText:job})).first().click();
    expect((await ack).status()).toBe(status);
  }
  await assign(409);
  await expect(row.locator('.ant-tag').getByText(who,{exact:true})).toHaveCount(0);
  await switchUser(page,'e2e-reviewer');
  await page.goto('/app/admin');
  await row.getByRole('button',{name:'核对详情'}).click();
  await expect(page.getByRole('dialog')).toContainText('outbound.ship');
  await page.getByPlaceholder('填写复核意见').fill('已核对发运职责');
  await page.getByRole('button',{name:'通过复核'}).click();
  await expect(row).toContainText('待原申请人提交');
  await switchUser(page,'e2e-issuer');
  await assign(200);
  await expect(row.locator('.ant-tag').getByText(who,{exact:true})).toBeVisible();
  await page.getByText('授权复核',{exact:true}).click();
  await expect(row).toContainText('已执行');
});

test('新账号尚无业务范围时能核实身份、修改口令并退出', async ({ page }) => {
  await login(page,'e2e-issuer');
  const who='pending'+Date.now();
  const response=await page.request.post('/v1/admin/principals',{
    headers:{authorization:'Bearer '+await token(page)},data:{code:who,kind:'user',password:PASSWORD}});
  expect(response.status()).toBe(200);
  await page.locator('.ant-layout-header .ant-dropdown-trigger').first().click();
  await page.getByText(/退\s*出\s*登\s*录/).first().click();
  async function enter(password:string) {
    await page.goto('/app/approvals');
    await page.getByLabel('账号').fill(who);
    await page.getByLabel('密码').fill(password);
    await page.getByRole('button',{name:/登\s*录/}).click();
    await expect(page.getByText('账号已登录，等待分配业务范围')).toBeVisible();
    await expect(page.locator('.ffwms-scope-bar')).toHaveCount(0);
  }
  await expect(page.getByLabel('账号')).toBeVisible();
  await enter(PASSWORD);
  await page.getByRole('link',{name:'修改密码'}).click();
  await page.getByLabel('当前密码').fill(PASSWORD);
  await page.getByLabel(/新密码/).fill(PASSWORD+'A');
  await page.getByRole('button',{name:/保\s*存/}).click();
  await expect(page.getByLabel('账号')).toBeVisible();
  await enter(PASSWORD+'A');
  await page.getByRole('button',{name:'退出登录'}).click();
  await expect(page.getByLabel('账号')).toBeVisible();
});
