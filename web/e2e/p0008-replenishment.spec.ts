import { expect, test } from '@playwright/test';
import { reviewed } from './support/review';
import { PASSWORD, switchUser, buildWarehouse, login, relogin, selectWarehouse,
  sql, business, submitOperation, token, stockOnShelf } from './support/console';

test('补货的组织者和现场移交员分别使用本人账号', async ({ page }) => {
  test.setTimeout(150_000);
  await login(page);
  const suffix = Date.now().toString(36).slice(-6).toUpperCase();
  const f = await buildWarehouse(page, await token(page), suffix);
  await relogin(page);
  const auth = await token(page);
  await stockOnShelf(page, auth, f, '10');
  const postings = () => sql('select count(*) from stock_ledger where warehouse_id='+f.warehouseId);

  async function prepare(path: string, data: Record<string, unknown>) {
    const r = await page.request.post('/v1/admin/' + path, { headers: { authorization: 'Bearer ' + auth }, data });
    expect(r.status(), path).toBe(200);
  }
  async function person(who: string, permissions: string[]) {
    await prepare('roles', { code: who, name: who, permissions: [
      'masterdata.read', 'stock.read', 'task.read', ...permissions,
    ] });
    await prepare('principals', { code: who, kind: 'user', password: PASSWORD });
    await prepare('principals/' + who + '/scopes', { warehouse_ids: [f.warehouseId], owner_ids: [f.ownerId] });
    await reviewed(page, auth, 'principals/' + who + '/roles', { role_code: who }, who, 'grant');
  }
  const dest=Number(sql("select id from location where warehouse_id="+f.warehouseId+
    " and code like 'C3Z"+suffix+"%' and id<>"+f.rack.id+" order by id limit 1"));
  expect(dest).toBeGreaterThan(0);
  await business(page, auth, 'CAP-IE-001',{action:'create_rule',warehouse_id:f.warehouseId,
    owner_id:f.ownerId,product_id:f.productId,from_location_id:f.rack.id,to_location_id:dest,
    min_level:'2',target_level:'6',uom:'EA'});
  await person('rp'+suffix,['task.write']);
  await person('rw'+suffix,['task.execute','task.post']);
  const drawer=page.locator('.ant-drawer-content');
  const stock=(id:number)=>Number(sql('select coalesce(sum(on_hand),0) from stock_balance where location_id='+id+
    ' and product_id='+f.productId));
  async function open(who:string) {
    await switchUser(page,who);
    await page.goto('/app/operations');
    await selectWarehouse(page,f.warehouseCode);
    await page.getByRole('tab',{name:'补货与退料'}).click();
    await page.getByRole('row').filter({hasText:f.sku}).getByText('补货与任务').click();
    await expect(drawer.getByText(new RegExp(f.sku)).first()).toBeVisible();
    await expect(page.getByRole('button',{name:'新建策略'})).toHaveCount(0);
  }
  const before=postings();
  await open('rp'+suffix);
  await drawer.getByRole('button',{name:'计算需求'}).click();
  await submitOperation(page,/计算补货需求：已完成/);
  await drawer.getByText('下达补货任务').click();
  await submitOperation(page,/下达补货任务：已完成/);
  await expect(drawer.getByText('取消任务')).toBeVisible();
  await expect(drawer.getByText('确认移交')).toHaveCount(0);
  expect(postings()).toBe(before);
  await page.goto('/app/operations');
  await open('rw'+suffix);
  await expect(drawer.getByText('计算需求')).toHaveCount(0);
  await expect(drawer.getByText('取消任务')).toHaveCount(0);
  await drawer.getByRole('button',{name:'确认移交'}).click();
  await submitOperation(page,/确认实物移交：已完成/);
  expect([stock(f.rack.id),stock(dest)]).toEqual([4,6]);
  expect(Number(postings())).toBe(Number(before)+2);
});
