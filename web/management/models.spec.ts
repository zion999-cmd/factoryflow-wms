import { test, expect } from '@playwright/test';
import { createServer } from 'node:http';
import { join } from 'node:path';
import { writeFileSync, unlinkSync, rmdirSync } from 'node:fs';
import { login } from '../e2e/support/console';

test('模型管理员检测、发布、复用历史与停用',async({page})=>{
  let count=0;
  const server=createServer((req,res)=>{
    req.resume();
    req.on('end',()=>{
      count++;
      res.end(JSON.stringify({done:true,eval_count:7,message:{tool_calls:[
        {function:{name:'check_connection',arguments:{value:'OK'}}}
      ]}})+'\n');
    });
  });
  await new Promise<void>(resolve=>server.listen(0,'127.0.0.1',resolve));
  const address=server.address();
  if(!address||typeof address==='string')throw Error('未获得端口');
  const dir=process.env.FFWMS_TEST_MODEL_DIR!;
  const path=join(dir,'local.toml');
  writeFileSync(path,'[connections.department]\nendpoint="http://127.0.0.1:'+address.port+'/chat"\nmodels=["service"]\nprotocol="ollama"\nceiling="current"\n',{mode:0o600,flag:'wx'});
  try{
    await login(page);
    await page.goto('/app/admin');
    await page.getByText('助手模型',{exact:true}).click();
    const selects=page.locator('label > select');
    await selects.nth(0).selectOption('department');
    await selects.nth(1).selectOption('service');
    await page.getByLabel('发布依据').fill('验收站检测');
    const enable=page.getByRole('button',{name:'发布启用'});
    await expect(enable).toBeDisabled();
    await page.getByText('检测连接与工具').click();
    await expect(enable).toBeEnabled();
    await selects.nth(2).selectOption('current');
    await expect(enable).toBeDisabled();
    await page.getByText('检测连接与工具').click();
    await enable.click();
    await expect(page.getByText(/模型已启用/)).toBeVisible();
    expect(count).toBe(2);
    await page.locator('.assistantEntry').click();
    await expect(page.locator('.assistantBox footer')).toContainText('department · service');
    await page.getByLabel('最小化助手').click();
    await page.getByLabel('发布依据').fill('暂停维护');
    await page.getByRole('button',{name:'发布停用'}).click();
    await expect(page.getByText(/模型已停用/)).toBeVisible();
    await page.getByText('载入待检').click();
    await expect(enable).toBeDisabled();
    await page.locator('.assistantEntry').click();
    await expect(page.locator('.assistantBox footer')).toContainText('管理员已停用');
    expect(count).toBe(2);
  }finally{
    server.close();
    unlinkSync(path);
    rmdirSync(dir);
  }
});
