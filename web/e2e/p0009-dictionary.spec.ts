import { execFileSync } from 'node:child_process';
import { expect, test } from '@playwright/test';
import { login, sql } from './support/console';

test('从应用模板批量维护任务取消原因并导出全筛选清单',async({page})=>{
  page.setDefaultTimeout(16_000);
  await login(page);
  await page.goto('/app/config/definitions');
  await page.getByRole('tab',{name:'业务原因'}).click();
  await page.locator('.ant-select-selector').filter({hasText:'通用业务原因'}).click();
  await page.locator('.ant-select-dropdown:visible .ant-select-item-option').filter({hasText:'任务取消原因'}).click();
  await page.getByRole('button',{name:'批量维护'}).click();
  const dialog=page.getByRole('dialog');
  await expect(dialog).toContainText('导入至 任务取消原因');
  const downloading=page.waitForEvent('download');
  await dialog.getByRole('button',{name:'下载导入模板'}).click();
  const prefix='001'+Date.now().toString(36).toUpperCase();
  const file=execFileSync('../backend/.venv/bin/python',['-c',`
from openpyxl import load_workbook
from io import BytesIO
import sys
with open(sys.argv[1],"rb") as src:
    book=load_workbook(src)
for i in range(27):
    book.active.append([sys.argv[2]+str(i),"待复核"+str(i),"否","现场说明"])
buf=BytesIO()
book.save(buf)
sys.stdout.buffer.write(buf.getvalue())`,await (await downloading).path(),prefix]);
  await dialog.getByLabel('选择导入工作簿').setInputFiles({name:'dictionary.xlsx',mimeType:
    'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',buffer:file});
  await expect(dialog.getByText('预览共 27 条')).toBeVisible();
  const query=`select count(*) from definition_item where group_code='reason.cancel' and code like '${prefix}%'`;
  expect(sql(query)).toBe('0');
  await dialog.getByRole('button',{name:'确认整批导入'}).click();
  await expect(dialog).toContainText('已导入，新增 27 条，更新 0 条。');
  expect(sql(query)).toBe('27');
  await expect(dialog.getByRole('button',{name:'返回定义清单'})).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(dialog).toBeHidden();
  await page.getByPlaceholder('搜索代码或名称').fill(prefix);
  await expect(page.getByText('共 27 项')).toBeVisible();
  const [exported]=await Promise.all([page.waitForEvent('download'),
    page.getByRole('button',{name:'导出筛选结果'}).click()]);
  expect(exported.suggestedFilename()).toBe('任务取消原因-定义清单.xlsx');
  execFileSync('../backend/.venv/bin/python',['-c',`
from openpyxl import load_workbook
import sys
with open(sys.argv[1],"rb") as src:
    rows=list(load_workbook(src).active.values)
assert len(rows)==28
assert {r[0] for r in rows[1:]}=={sys.argv[2]+str(i) for i in range(27)}
assert all(r[3:5]==("启用",1) for r in rows[1:])`,await exported.path(),prefix]);
});
