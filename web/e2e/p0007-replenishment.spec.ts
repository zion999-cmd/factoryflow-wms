import { expect, test } from '@playwright/test';
import { buildWarehouse, login, relogin, searchPick, selectWarehouse,
  sql, stockOnShelf, submitOperation, token } from './support/console';

const evidence = process.env.FFWMS_EVIDENCE
  ? '../docs/evidence/' + process.env.FFWMS_EVIDENCE : '../docs/evidence/p0007/replenishment';

test('补货策略计算、下达、确认，退料取消和再移交', async ({ page }) => {
  test.setTimeout(180_000);
  const errors: string[] = [];
  page.on('response', r => { if (r.status() >= 500) errors.push(new URL(r.url()).pathname); });
  await login(page);
  const suffix = Date.now().toString(36).slice(-6).toUpperCase();
  const f = await buildWarehouse(page, await token(page), suffix);
  await relogin(page);
  await stockOnShelf(page, await token(page), f, '20');
  const reserve = f.rack;
  const target = sql("select code from location where warehouse_id=" + f.warehouseId
    + " and code like 'C3Z" + suffix + "%' and id<>" + reserve.id + " order by id limit 1");
  expect(target).toBeTruthy();
  const stock = (code: string) => Number(sql('select coalesce(sum(b.on_hand),0) from stock_balance b '
    + 'join location l on b.location_id=l.id where b.product_id=' + f.productId + " and l.code='" + code + "'"));
  await page.goto('/app/operations');
  await selectWarehouse(page, f.warehouseCode);
  await page.getByRole('tab', { name: '补货与退料' }).click();
  await page.getByRole('button', { name: '新建策略' }).click();
  const modal = page.locator('.ant-modal-content');
  const selectors = modal.locator('.ant-select-selector');
  await searchPick(page, selectors.nth(0), 'C3OWN' + suffix);
  await searchPick(page, selectors.nth(1), f.sku);
  await expect(modal.getByLabel('基本单位')).toHaveValue('EA');
  await searchPick(page, selectors.nth(2), reserve.code);
  // Source and target use the same catalogue. The closing source popup still
  // contains the target code, so match only the target combobox's own list.
  await selectors.nth(3).click();
  const destination = modal.getByLabel('目标库位');
  await destination.fill(target);
  const listId = await destination.getAttribute('aria-controls');
  expect(listId).toBeTruthy();
  const popup = page.locator('.ant-select-dropdown:visible').filter({
    has: page.locator(`[id="${listId}"]`),
  });
  await popup.locator(`.ant-select-item-option[title="${target}"]:visible`).click();
  await expect(selectors.nth(3)).toContainText(target);
  await modal.getByLabel('最小量').fill('4');
  await modal.getByLabel('目标量').fill('11');
  await modal.getByLabel('安全库存').fill('3');
  await modal.getByLabel('补货批量').fill('2');
  await submitOperation(page, /新建补货策略：已完成/);
  await page.getByRole('row').filter({ hasText: f.sku }).getByText('补货与任务').click();
  const drawer = page.locator('.ant-drawer-content');
  await drawer.getByRole('button', { name: '计算需求' }).click();
  await submitOperation(page, /计算补货需求：已完成/);
  await expect(drawer.getByText(/建议从.*补入 10(\.0+)? EA/)).toBeVisible();
  await drawer.getByText('下达补货任务').click();
  await submitOperation(page, /下达补货任务：已完成/);
  const submit = drawer.getByRole('button', { name: '确认移交' });
  await expect(submit).toHaveCount(1);
  expect([stock(reserve.code), stock(target)]).toEqual([20, 0]);
  await submit.click();
  await submitOperation(page, /确认实物移交：已完成/);
  await expect(submit).toHaveCount(0);
  expect([stock(reserve.code), stock(target)]).toEqual([10, 10]);
  for (const cancel of [true, false]) {
    await drawer.getByRole('button', { name: '安排退料' }).click();
    await modal.getByLabel(/作业数量/).fill('3');
    await modal.getByLabel('退料原因').fill('退回暂不需要的物料');
    await submitOperation(page, /安排退料：已完成/);
    if (cancel) {
      await drawer.getByText('取消任务').click();
      await modal.getByLabel('原因').fill('现场尚未交接');
      await submitOperation(page, /取消未执行任务：已完成/);
      await expect(submit).toHaveCount(0);
      expect([stock(reserve.code), stock(target)]).toEqual([10, 10]);
    } else {
      await submit.click();
      await submitOperation(page, /确认实物移交：已完成/);
      await expect(submit).toHaveCount(0);
    }
  }
  expect([stock(reserve.code), stock(target)]).toEqual([13, 7]);
  await expect(drawer.getByRole('row')).toHaveCount(4);
  await page.screenshot({ animations: 'disabled', path: evidence + '/screenshots/replenishment.png', fullPage: true });
  expect(errors).toEqual([]);
});
