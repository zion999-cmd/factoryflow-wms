import { openStation } from './support/console';
import { expect, test, type Page } from '@playwright/test';
import { APPROVER, buildWarehouse, business, login, relogin, searchPick, selectWarehouse, sql,
  stockOnShelf, submitOperation, token } from './support/console';
import { role, staff } from './support/staff';

const evidence = process.env.FFWMS_EVIDENCE
  ? '../docs/evidence/' + process.env.FFWMS_EVIDENCE : '../docs/evidence/p0007/incidents';

for (const repack of [false, true]) {
  test(repack ? '损坏包装独立判定、同位换装与守恒' :
    '异常登记、独立判定、审批恢复、核销、实物处置与结案', async ({ page, browser }) => {
    test.setTimeout(180_000);
    const errors: string[] = [];
    const watch = (p: Page) => p.on('response', r => { if (r.status() >= 500) errors.push(new URL(r.url()).pathname); });
    watch(page);
    await login(page);
    const auth = await token(page);
    const suffix = Date.now().toString(36).slice(-6).toUpperCase();
    const f = await buildWarehouse(page, auth, suffix);
    const lead = 'judge' + suffix;
    await role(page, auth, lead, '独立判定岗' + suffix,
      ['stock.read', 'incident.read', 'incident.decide', 'masterdata.read']);
    await staff(page, auth, lead, lead, { warehouses: [f.warehouseId], owners: [f.ownerId] });
    await relogin(page);
    await stockOnShelf(page, await token(page), f, '10');
    const box = 'FRESH' + suffix;
    const boxType = 'RPK' + suffix;
    if (repack) {
      // A container whose physical facts are unknown cannot stand in a location that declares
      // dimensions and weight (the check refuses to assume), so the scenario declares a real
      // container type first: tare, dimensions and a load limit, then an empty container of it.
      await business(page, await token(page), 'CAP-HU-008', {
        action: 'create', code: boxType, name: '换装纸箱' + suffix,
        mixing_policy: 'SINGLE_PRODUCT', max_weight_kg: '50', tare_weight_kg: '1',
        length_cm: '40', width_cm: '30', height_cm: '30',
      });
      await business(page, await token(page), 'CAP-WEB-016', {
        action: 'create', warehouse_id: f.warehouseId, owner_id: f.ownerId, code: box,
        hu_type: boxType,
      });
    }
    const reference = 'DMG' + suffix;
    const stock = () => sql('select sum(on_hand)::int, sum(held)::int from stock_balance where product_id=' + f.productId);
    const open = async (p: Page) => {
      await openStation(p, 'incidents');
      // A full reload rebuilds the header scope from the first authorised warehouse, so the
      // case's own warehouse has to be selected before the ledger can list it.
      await selectWarehouse(p, f.warehouseCode);
      await p.getByRole('button', { name: reference }).click();
      return p.locator('.ant-drawer-content:visible');
    };
    const act = async (p: Page, label: string, note: string) => {
      await p.locator('.ant-drawer-content:visible').getByRole('button', { name: label }).click();
      const modal = p.locator('.ant-modal-content');
      await modal.locator('textarea').fill(note);
      await modal.getByLabel('凭据或关联单号').fill(reference + label);
      await submitOperation(p, new RegExp(label + '：已完成'));
    };
    await openStation(page, 'inventory');
    await selectWarehouse(page, f.warehouseCode);
    await page.getByRole('row').filter({ hasText: f.sku }).getByRole('button', { name: '登记异常' }).click();
    const modal = page.locator('.ant-modal-content');
    await modal.getByLabel('发现单号').fill(reference);
    for (const [index, label] of ['保管', repack ? '包装或载具受损' : '损毁'].entries()) {
      await modal.locator('.ant-select-selector').nth(index).click();
      await page.locator('.ant-select-dropdown:visible .ant-select-item-option').filter({ hasText: label }).click();
    }
    await modal.getByLabel('影响数量').fill('4');
    await modal.getByLabel('发现情况').fill(repack ? '四件包装受损' : '破损四件');
    await modal.getByLabel('凭据或关联单号').fill('照片' + suffix);
    await submitOperation(page, /登记异常：已完成/);
    expect(stock()).toBe('10|4');
    await page.getByRole('tab', { name: '库存保护' }).click();
    const protectedRow = page.getByRole('row').filter({ hasText: f.sku });
    await expect(protectedRow).toContainText('异常隔离');
    await expect(protectedRow.getByRole('button', { name: '办理解冻' })).toHaveCount(0);
    await protectedRow.getByRole('button', { name: reference }).click();
    await expect(page.locator('.ant-drawer-content:visible').getByText('待调查', { exact: true })).toBeVisible();
    const drawer = await open(page);
    await act(page, '记录调查结论', repack ? '物料正常，外包装需更换' : '核实无法修复');
    await expect(drawer.getByText('待判定', { exact: true })).toBeVisible();
    await expect(drawer.getByRole('button', { name: '判定报废' })).toHaveCount(0);
    const judge = await browser.newPage();
    watch(judge);
    await login(judge, lead);
    const decision = await open(judge);
    if (repack) {
      await act(judge, '判定换装', '更换包装');
      await expect(decision.getByText('待实际换装', { exact: true })).toBeVisible();
      await judge.close();
      await drawer.getByRole('button', { name: '刷新原案' }).click();
      await drawer.getByRole('button', { name: '确认实际换装' }).click();
      await modal.getByLabel('扫描原库位').fill(f.rack.code);
      await searchPick(page, modal.locator('.ant-select-selector'), box);
      await modal.getByLabel('扫描目标容器').fill(box);
      await modal.getByLabel('实际换装说明').fill('包装更换完成');
      await modal.getByLabel('凭据或关联单号').fill('工票' + suffix);
      await submitOperation(page, /确认实际换装：已完成/);
      await expect(drawer.getByText('实际换入容器 ' + box)).toBeVisible();
      expect(stock()).toBe('10|0');
      expect(sql("select sum(b.on_hand)::int from stock_balance b join inventory_identity i on b.identity_id=i.id " +
        "join handling_unit h on i.hu_id=h.id where h.code='" + box + "'")).toBe('4');
      await act(page, '核实结案', '核实包装完好');
      await expect(drawer.getByText('已结案', { exact: true })).toBeVisible();
      await page.screenshot({ animations: 'disabled', path: evidence + '/screenshots/repacked.png' });

      // ---- old box → new box, by a responsible person with exactly the five permissions the
      // contract names, and with a note longer than 64 characters (the container relation keeps
      // the whole reason; it used to fail with a server error past 64).
      const second = 'FRESH2' + suffix;
      const adminAuth = await token(page);
      await business(page, adminAuth, 'CAP-WEB-016', {
        action: 'create', warehouse_id: f.warehouseId, owner_id: f.ownerId, code: second,
        hu_type: boxType,
      });
      const packer = 'pack' + suffix;
      await role(page, adminAuth, packer, '异常经办' + suffix,
        ['stock.read', 'incident.read', 'incident.write', 'count.write', 'hu.write']);
      await staff(page, adminAuth, packer, packer,
        { warehouses: [f.warehouseId], owners: [f.ownerId] });
      const packerPage = await browser.newPage();
      watch(packerPage);
      await login(packerPage, packer);
      const secondReference = 'DMGB' + suffix;
      await openStation(packerPage, 'inventory');
      await packerPage.getByRole('row').filter({ hasText: box })
        .getByRole('button', { name: '登记异常' }).click();
      const reportModal = packerPage.locator('.ant-modal-content');
      await reportModal.getByLabel('发现单号').fill(secondReference);
      for (const [index, label] of ['保管', '包装或载具受损'].entries()) {
        await reportModal.locator('.ant-select-selector').nth(index).click();
        await packerPage.locator('.ant-select-dropdown:visible .ant-select-item-option')
          .filter({ hasText: label }).click();
      }
      await reportModal.getByLabel('影响数量').fill('2');
      await reportModal.getByLabel('发现情况').fill('箱内两件外包装再次受损');
      await reportModal.getByLabel('凭据或关联单号').fill('照片B' + suffix);
      await submitOperation(packerPage, /登记异常：已完成/);
      expect(stock()).toBe('10|2');

      const openBoxCase = async (p: Page) => {
        await openStation(p, 'incidents');
        await selectWarehouse(p, f.warehouseCode);
        await p.getByRole('button', { name: secondReference }).click();
        return p.locator('.ant-drawer-content:visible');
      };
      const actOn = async (p: Page, label: string, note: string) => {
        await p.locator('.ant-drawer-content:visible').getByRole('button', { name: label }).click();
        const form = p.locator('.ant-modal-content');
        await form.locator('textarea').fill(note);
        await form.getByLabel('凭据或关联单号').fill(secondReference + label);
        await submitOperation(p, new RegExp(label + '：已完成'));
      };
      const packerDrawer = await openBoxCase(packerPage);
      await actOn(packerPage, '记录调查结论', '箱体破损，物料完好');
      const judge2 = await browser.newPage();
      watch(judge2);
      await login(judge2, lead);
      const decision2 = await openBoxCase(judge2);
      await actOn(judge2, '判定换装', '更换外箱');
      await expect(decision2.getByText('待实际换装', { exact: true })).toBeVisible();
      await judge2.close();
      await packerDrawer.getByRole('button', { name: '刷新原案' }).click();
      await packerDrawer.getByRole('button', { name: '确认实际换装' }).click();
      const repackForm = packerPage.locator('.ant-modal-content');
      const longNote = '现场核对原箱封条破损、箱内两件外包装受潮，逐件复核批次序列与质量状态一致，换入同层位备用新箱并重新贴标。'.repeat(2);
      expect(longNote.length).toBeGreaterThan(64);
      await repackForm.getByLabel('扫描原库位').fill(f.rack.code);
      await repackForm.getByLabel('扫描原容器').fill(box);
      await searchPick(packerPage, repackForm.locator('.ant-select-selector'), second);
      await repackForm.getByLabel('扫描目标容器').fill(second);
      await repackForm.getByLabel('实际换装说明').fill(longNote);
      await repackForm.getByLabel('凭据或关联单号').fill('工票B' + suffix);
      await submitOperation(packerPage, /确认实际换装：已完成/);
      await expect(packerDrawer.getByText('实际换入容器 ' + second)).toBeVisible();
      const contentOf = (code: string) => sql(
        "select coalesce(sum(b.on_hand),0)::int from stock_balance b " +
        "join inventory_identity i on b.identity_id=i.id " +
        "join handling_unit h on i.hu_id=h.id where h.code='" + code + "'");
      expect(contentOf(box)).toBe('2');
      expect(contentOf(second)).toBe('2');
      expect(stock()).toBe('10|0');
      // the whole note is kept (nothing truncated to the 64-character relation column)
      expect(sql("select length(reason) from hu_relation where kind='repack' and to_hu_id in " +
        "(select id from handling_unit where code in ('" + box + "','" + second + "')) order by id desc limit 1"))
        .toBe(String(longNote.length));
      await actOn(packerPage, '核实结案', '核对新箱与实物');
      await expect(packerDrawer.getByText('已结案', { exact: true })).toBeVisible();
      await packerPage.screenshot({ animations: 'disabled', path: evidence + '/screenshots/repacked-box.png' });
      await packerPage.close();
      expect(errors).toEqual([]);
      return;
    }
    await act(judge, '判定报废', '核对证据同意报废');
    await expect(decision.getByText('待审批核销', { exact: true })).toBeVisible();
    await judge.close();
    await drawer.getByRole('button', { name: '刷新原案' }).click();
    await drawer.getByRole('button', { name: '申请报废审批' }).click();
    await expect(drawer.getByText('待独立审批', { exact: true })).toBeVisible();
    expect(stock()).toBe('10|4');
    const approver = await browser.newPage();
    watch(approver);
    await login(approver, APPROVER);
    await approver.getByRole('menuitem', { name: '审批中心' }).click();
    await approver.getByRole('button', { name: /^[0-9a-f]{8}…$/ }).first().click();
    await approver.getByRole('button', { name: /批\s*准/ }).click();
    await expect(approver.locator('.ant-drawer').getByText('可执行')).toBeVisible();
    await approver.close();
    await open(page);
    await drawer.getByRole('button', { name: '批准后核销' }).click();
    await expect(drawer.getByText('已核销待实物处置', { exact: true })).toBeVisible();
    await expect(drawer.getByRole('button', { name: '核实结案' })).toHaveCount(0);
    expect(stock()).toBe('6|0');
    await page.screenshot({ animations: 'disabled', path: evidence + '/screenshots/posted.png', fullPage: true });
    await act(page, '确认实物处置', '移交现场回收组');
    await act(page, '核实结案', '核对交接与扣减');
    await expect(drawer.getByText('已结案', { exact: true })).toBeVisible();
    expect(sql("select count(*) from stock_ledger where movement_type='scrap' and qty_change=-4 and product_id=" +
      f.productId)).toBe('1');
    expect(stock()).toBe('6|0');
    await page.screenshot({ animations: 'disabled', path: evidence + '/screenshots/closed.png', fullPage: true });
    expect(errors).toEqual([]);
  });
}
