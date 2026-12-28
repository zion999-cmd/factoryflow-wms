import console from 'node:console';
import process from 'node:process';
import { chromium, expect } from '@playwright/test';

const [warehouse, order, task, sku] = process.argv.slice(2);
const baseURL = process.env.FFWMS_CLI_TEST_URL;
if (!['http://127.0.0.1:18365','http://127.0.0.1:18366','http://127.0.0.1:18605'].includes(baseURL)) throw new Error('仅限本机联验站');
const browser = await chromium.launch();
try {
  const page = await browser.newPage({baseURL});
  await page.goto('/app/');
  await page.getByLabel('账号').fill('admin');
  await page.getByLabel('密码').fill(process.env.FFWMS_CLI_TEST_PASSWORD);
  await page.getByRole('button',{name:/登\s*录/}).click();
  await expect(page.getByRole('heading',{name:'运营工作台'})).toBeVisible({timeout:20000});
  async function choose(selector){
    await page.locator(selector+' .ant-select').first().click();
    await page.keyboard.type(warehouse);
    await page.locator('.ant-select-dropdown:visible .ant-select-item-option').filter({hasText:warehouse}).first().click();
  }
  await page.goto('/app/outbound?search='+order);
  await choose('.ffwms-scope-bar');
  await expect(page.getByRole('row').filter({hasText:order}).first()).toBeVisible({timeout:20000});
  await page.setViewportSize({width:390,height:844});
  await page.goto('/app/pda/tasks');
  await choose('.fieldScope');
  const row=page.locator('article').filter({hasText:task});
  await expect(row).toBeVisible({timeout:20000});
  const scanner=row.getByLabel('扫描实物编码');
  await scanner.fill(sku);
  await scanner.press('Enter');
  await row.getByLabel('实际数量').fill('4');
  await row.getByText('确认本行拣货').click();
  await row.getByText('拣货过账',{exact:true}).click();
  await page.locator('.ant-modal-content').last().getByRole('button',{name:/提\s*交/}).click();
  await expect(page.getByText(/拣货过账 .*：已完成/).first()).toBeVisible({timeout:25000});
  console.log('Web + PDA',order,task);
} finally {
  await browser.close();
}
