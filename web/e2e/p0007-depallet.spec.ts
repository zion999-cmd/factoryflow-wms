import { openStation } from './support/console';
import { expect, test } from '@playwright/test';
import type { Page } from '@playwright/test';
import { business, buildWarehouse, expandRow, login, openRow, relogin, searchPick,
  selectWarehouse, sql, submitOperation, token } from './support/console';
import type { Fixture } from './support/console';

const evidence = process.env.FFWMS_EVIDENCE
  ? `../docs/evidence/${process.env.FFWMS_EVIDENCE}` : '../docs/evidence/p0007/hu-split';

/** Ten pieces on a real container, put away to the rack (environment set-up only). */
async function stockInContainer(page: Page, auth: string, f: Fixture, huCode: string,
                                qty: string) {
  const call = (key: string, payload: Record<string, unknown>) => business(page, auth, key, payload);
  // the rack states a weight limit, so the pallet must have known physical facts
  const typeCode = `DEPPLT${f.suffix}`;
  await call('CAP-HU-008', {
    action: 'create', code: typeCode, name: '托盘' + f.suffix, mixing_policy: 'SINGLE_PRODUCT',
    max_weight_kg: '200', tare_weight_kg: '10', length_cm: '50', width_cm: '40',
    height_cm: '15', max_bearing_weight_kg: '500',
  });
  const created = await call('CAP-WEB-016', {
    action: 'create', code: huCode, owner_id: f.ownerId, warehouse_id: f.warehouseId,
    hu_type: typeCode,
  }) as { hu_id: number };
  await call('CAP-IN-006', {
    order_no: `DEPIN${f.suffix}`, owner_id: f.ownerId, warehouse_id: f.warehouseId,
    dispatch: true, lines: [{ product_id: f.productId, expected_qty: qty, uom: 'EA' }],
  });
  const receipt = await call('CAP-IN-007', {
    inbound_order_id: Number(sql(`select id from inbound_order where order_no='DEPIN${f.suffix}'`)),
    receipt_no: `DEPRC${f.suffix}`, dock_location_id: f.dock.id,
  });
  await call('CAP-IN-008', {
    receipt_id: Number(receipt.receipt_id), line_no: 1, qty,
    hu_allocations: [{ qty, hu_id: Number(created.hu_id) }],
  });
  await call('CAP-PA-004', {
    warehouse_id: f.warehouseId,
    demand_ids: [Number(sql(`select id from putaway_demand
      where warehouse_id=${f.warehouseId} and state='pending' order by id desc limit 1`))],
  });
  const task = Number(sql(`select id from warehouse_task
    where warehouse_id=${f.warehouseId} and kind='putaway' order by id desc limit 1`));
  await call('CAP-TASK-010', { task_id: task, line_no: 1, qty, to_location_id: f.rack.id });
  await call('CAP-PA-005', { task_id: task });
  return Number(created.hu_id);
}

test('整托部分拣货脱托，散件装箱封箱后绑定发运', async ({ page }) => {
  test.setTimeout(150_000);
  const failures: string[] = [];
  page.on('response', response => {
    if (response.status() >= 500) failures.push(new URL(response.url()).pathname);
  });
  await login(page);
  const suffix = Date.now().toString(36).slice(-6).toUpperCase();
  const name = 'DEP' + suffix;
  const auth = await token(page);
  const f = await buildWarehouse(page, auth, suffix);
  const palletHuId = await stockInContainer(page, auth, f, `DEPHU${suffix}`, '10');
  await relogin(page);
  const account = await token(page);
  const call = (key: string, payload: Record<string, unknown>) => business(page, account, key, payload);
  const { order_id } = await call('CAP-OUT-001', {
    order_no: name, warehouse_id: f.warehouseId, owner_id: f.ownerId,
    staging_location_id: f.staging.id, lines: [{ product_id: f.productId, qty: '6' }],
  });
  await call('CAP-OUT-002', { order_id });
  await call('CAP-OUT-003', { order_id });
  const { task_id, task_no } = await call('CAP-WEB-014', {
    order_id, staging_location_id: f.staging.id,
  });
  await call('CAP-TASK-008', { task_id, assignee: 'picker' });

  // --- pick: five of the six ordered, taken out of the container on the rack
  await page.goto('/app/tasks');
  await selectWarehouse(page, f.warehouseCode);
  const task = new RegExp(String(task_no));
  await expandRow(page, task);
  await page.getByRole('button', { name: '拣货确认' }).click();
  const modal = page.locator('.ant-modal-content');
  await expect(modal.getByPlaceholder('实拣数量')).toHaveValue(/^6(\.0+)?$/);
  await modal.getByPlaceholder('实拣数量').fill('5');
  await modal.locator('.ant-select-selector').last().click();
  await page.locator('.ant-select-dropdown:visible').getByText('发现损坏', { exact: true }).click();
  await modal.getByLabel('现场说明（可选）').fill('一件外包装破损，未拣出');
  await submitOperation(page, /拣货确认 .*：已完成/);
  await expandRow(page, task);
  await page.getByRole('button', { name: '拣货过账' }).click();
  await submitOperation(page, /拣货过账 .*：已完成/);

  // the picked five are loose stock at the stage; the pallet keeps five on the rack
  expect(sql(`select coalesce(sum(sb.on_hand),0) from stock_balance sb
    join inventory_identity i on i.id=sb.identity_id
    where sb.location_id=${f.staging.id} and i.hu_id is null`)).toBe('5.0000');
  expect(sql(`select coalesce(sum(sb.on_hand),0) from stock_balance sb
    join inventory_identity i on i.id=sb.identity_id
    where sb.location_id=${f.rack.id} and i.hu_id=${palletHuId}`)).toBe('5.0000');

  // --- packing: open a box for the loose pieces, pack the five, seal it
  await openStation(page, 'outbound');
  await selectWarehouse(page, f.warehouseCode);
  await openRow(page, name);
  const packing = page.locator('.ant-drawer');
  const boxHu = `DEPBOX${suffix}`;
  const box = await call('CAP-WEB-016', {
    action: 'create', code: boxHu, owner_id: f.ownerId, warehouse_id: f.warehouseId,
  }) as { hu_id: number };
  const boxHuId = Number(box.hu_id);
  await packing.getByRole('button', { name: /^开\s*箱$/ }).click();
  const openUnit = page.getByRole('dialog', { name: new RegExp(`开箱（出库单 ${name}）`) });
  await openUnit.getByLabel('包装单元编码').fill(`DEPCK${suffix}`);
  await searchPick(page, openUnit.locator('.ant-select-selector').first(), boxHu);
  await submitOperation(page, /开箱.*：已完成/);
  expect(sql(`select state from packing_unit where code='DEPCK${suffix}'`)).toBe('open');

  await packing.getByRole('button', { name: '核对并装箱' }).click();
  await page.locator('.ant-modal-content').getByLabel('实装数量').fill('5');
  await submitOperation(page, /装箱（.*：已完成/);
  // the whole staged quantity moved into the box: the binding keeps the pick posting that
  // produced the loose identity as its proof, and the box identity is now the staged stock
  expect(sql(`select b.hu_id = ${boxHuId}, b.packing_unit_id is not null,
      b.pick_command_id = (select lc.command_id from stock_ledger lc
        where lc.movement_type='pick' and lc.qty_change < 0
          and lc.identity_id <> b.identity_id order by lc.id desc limit 1)
    from staging_binding b join outbound_allocation a on a.id=b.allocation_id
    join outbound_line l on l.id=a.order_line_id join outbound_order o on o.id=l.order_id
    where o.order_no='${name}'`)).toBe('t|t|t');
  expect(sql(`select count(*), coalesce(sum(qty_change),0) from stock_ledger
    where command_id=(select b.pick_command_id from staging_binding b
      join outbound_allocation a on a.id=b.allocation_id
      join outbound_line l on l.id=a.order_line_id join outbound_order o on o.id=l.order_id
      where o.order_no='${name}')`)).toBe('2|0.0000');
  await packing.getByRole('button', { name: /^封\s*箱$/ }).click();
  await submitOperation(page, /封箱 DEPCK.*：已完成/);
  expect(sql(`select state from packing_unit where code='DEPCK${suffix}'`)).toBe('sealed');
  await expect(packing.getByText('已封箱', { exact: true })).toBeVisible();
  await page.screenshot({ path: `${evidence}/screenshots/packed.png`,
    fullPage: true, animations: 'disabled' });

  // --- ship: create the shipment from the staged binding, bind the box, dispatch
  await packing.getByRole('button', { name: '创建发运单' }).click();
  const shipCreate = page.locator('.ant-modal-content');
  await shipCreate.getByLabel('发运单号').fill(`DEPSHP${suffix}`);
  await shipCreate.getByRole('button', { name: /提\s*交/ }).click();
  await expect(page.getByText(/从暂存创建发运单 .*：已完成/)).toBeVisible({ timeout: 20_000 });
  await packing.getByRole('button', { name: `查看 DEPCK${suffix}` }).click();
  await packing.getByRole('button', { name: '绑定发运单' }).click();
  await submitOperation(page, /绑定发运单（.*：已完成/);
  await packing.getByRole('button', { name: `发运 DEPSHP${suffix}` }).click();
  await submitOperation(page, /发运 .*：已完成/);

  expect(sql(`select state from packing_unit where code='DEPCK${suffix}'`)).toBe('shipped');
  expect(sql(`select state from shipment where shipment_no='DEPSHP${suffix}'`)).toBe('shipped');
  expect(sql(`select o.state from outbound_order o where o.order_no='${name}'`))
    .toBe('partially_shipped');
  expect(sql(`select b.qty,b.shipped_qty,b.state,coalesce(i.hu_id,0)
    from staging_binding b join inventory_identity i on i.id=b.identity_id
    join outbound_allocation a on a.id=b.allocation_id
    join outbound_line l on l.id=a.order_line_id join outbound_order o on o.id=l.order_id
    where o.order_no='${name}' order by b.id`))
    .toBe('5.0000|5.0000|fulfilled|' + boxHuId);
  const stock = sql(`select coalesce(sum(sb.on_hand),0), coalesce(sum(sb.reserved),0)
    from stock_balance sb join location l on l.id=sb.location_id
    where l.warehouse_id=${f.warehouseId} and sb.product_id=${f.productId}`);
  expect(stock).toBe('5.0000|1.0000');
  expect(sql(`select count(*), coalesce(sum(sl.qty_change),0) from stock_ledger sl
    join location l on l.id=sl.location_id
    where l.warehouse_id=${f.warehouseId} and sl.movement_type='shipment'`)).toBe('1|-5.0000');
  await expect(packing.getByRole('button', { name: `发运 DEPSHP${suffix}` })).toHaveCount(0);
  await page.screenshot({ path: `${evidence}/screenshots/shipped.png`,
    fullPage: true, animations: 'disabled' });
  expect(failures).toEqual([]);
});
