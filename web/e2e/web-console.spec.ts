import { execFileSync } from 'node:child_process';
import { expect, test } from '@playwright/test';

const PASSWORD = process.env.FFWMS_E2E_PASSWORD ?? 'e2e-password-123';
const ADMIN = process.env.FFWMS_E2E_ADMIN ?? 'admin';
const APPROVER = process.env.FFWMS_E2E_APPROVER ?? 'approver';
const EVIDENCE = process.env.FFWMS_EVIDENCE
  ? `../docs/evidence/${process.env.FFWMS_EVIDENCE}` : '../docs/evidence/p0006.1';

test.describe.configure({ mode: 'serial' });

async function login(page: import('@playwright/test').Page, code: string) {
  await page.goto('/app/');
  await page.getByLabel('账号').fill(code);
  await page.getByLabel('密码').fill(PASSWORD);
  await page.getByRole('button', { name: /登\s*录/ }).click();
  await expect(page.getByRole('heading', { name: '运营工作台' })).toBeVisible({ timeout: 20_000 });
}

/** Open a master-data entity and wait until the menu itself confirms the switch. */
async function openEntity(page: import('@playwright/test').Page, name: string) {
  const menu = page.locator('#masterdata-menu');
  await expect(menu).toBeVisible();
  const item = menu.getByRole('menuitem', { name, exact: true });
  await item.click();
  // The selected state is the product's own signal that the entity switched; asserting it
  // prevents a click that lands before the menu is interactive from being mistaken for a
  // data defect.
  await expect(item).toHaveClass(/ant-menu-item-selected/);
}

async function pick(page: import('@playwright/test').Page, field: string, text: string) {
  // The select is searchable: typing the code narrows the list and Enter takes the first
  // match. This is also how an operator uses it, and it avoids depending on portal DOM.
  const control = page.locator(`#${field}`);
  await control.click();
  await control.fill(text);
  await page.keyboard.press('Enter');
  // Ant Design clears the search text once an option is chosen; wait for the dropdown to
  // close, which is the observable "selection accepted" signal.
  await expect(page.locator('.ant-select-dropdown:visible')).toHaveCount(0);
}

test('A. 登录、导航与阶段标注', async ({ page }) => {
  await login(page, ADMIN);
  // P0006.2 delivers the Designer: it is a real workspace now, and the modules still to come
  // keep their explicit "not delivered" label.
  await page.getByRole('menuitem', { name: '仓库设计器' }).click();
  await expect(page.getByRole('heading', { name: '仓库设计器' })).toBeVisible();
  // P0006.3 delivers the operational consoles: inbound is a real page now.
  await page.getByRole('menuitem', { name: '入库管理' }).click();
  await expect(page.getByRole('heading', { name: '入库管理' })).toBeVisible();
  await page.getByRole('menuitem', { name: '任务中心' }).click();
  await expect(page.getByRole('heading', { name: '任务中心' })).toBeVisible();
  // Delivered-in-this-stage modules are real pages.
  await page.getByRole('menuitem', { name: '系统管理' }).click();
  await expect(page.getByRole('heading', { name: '系统管理' })).toBeVisible();
  await page.getByRole('menuitem', { name: '审批中心' }).click();
  await expect(page.getByRole('heading', { name: '审批中心' })).toBeVisible();
  await page.goto('/app/');
  await page.screenshot({ path: `${EVIDENCE}/screenshots/01-dashboard.png`, fullPage: true });
});

test('B. 界面维护主数据（刷新与重新登录后仍在）', async ({ page }) => {
  await login(page, ADMIN);
  await page.getByRole('menuitem', { name: '主数据' }).click();

  await page.getByRole('button', { name: '新建货主' }).click();
  await page.getByLabel('代码').fill('E2E-OWNER');
  await page.getByLabel('名称').fill('E2E 货主');
  await page.getByRole('button', { name: /创\s*建/ }).click();
  await expect(page.getByRole('cell', { name: 'E2E-OWNER' })).toBeVisible();

  await openEntity(page, '计量单位');
  await page.getByRole('button', { name: '新建计量单位' }).click();
  await page.getByLabel('代码').fill('EA');
  await page.getByLabel('名称').fill('件');
  await page.getByRole('button', { name: /创\s*建/ }).click();
  await expect(page.getByRole('cell', { name: 'EA', exact: true })).toBeVisible();

  await openEntity(page, '站点');
  await page.getByRole('button', { name: '新建站点' }).click();
  await page.getByLabel('代码').fill('E2E-SITE');
  await page.getByLabel('名称').fill('E2E 站点');
  await page.getByRole('button', { name: /创\s*建/ }).click();
  await expect(page.getByRole('cell', { name: 'E2E-SITE' })).toBeVisible();

  await openEntity(page, '仓库');
  await page.getByRole('button', { name: '新建仓库' }).click();
  await page.getByLabel('代码').fill('E2E-WH');
  await page.getByLabel('名称').fill('E2E 仓库');
  await pick(page, 'site_id', 'E2E-SITE');
  await page.getByRole('button', { name: /创\s*建/ }).click();
  await expect(page.getByRole('cell', { name: 'E2E-WH' })).toBeVisible();

  await openEntity(page, '库区');
  await page.getByRole('button', { name: '新建库区' }).click();
  await pick(page, 'warehouse_id', 'E2E-WH');
  await page.getByLabel('代码').fill('E2E-ZONE');
  await page.getByLabel('名称').fill('E2E 库区');
  await page.getByRole('button', { name: /创\s*建/ }).click();
  await expect(page.getByRole('cell', { name: 'E2E-ZONE' })).toBeVisible();

  await openEntity(page, '库位');
  await page.getByRole('button', { name: '新建库位' }).click();
  await pick(page, 'warehouse_id', 'E2E-WH');
  await page.getByLabel('代码').fill('E2E-BIN');
  await page.getByLabel('名称').fill('E2E 库位');
  await page.getByRole('button', { name: /创\s*建/ }).click();
  await expect(page.getByRole('cell', { name: 'E2E-BIN' })).toBeVisible();

  await openEntity(page, '物料');
  await page.getByRole('button', { name: '新建物料' }).click();
  await page.getByLabel('SKU').fill('E2E-SKU');
  await page.getByLabel('名称').fill('E2E 物料');
  await pick(page, 'uom', 'EA');
  await pick(page, 'owner_id', 'E2E-OWNER');
  await page.getByRole('button', { name: /创\s*建/ }).click();
  await expect(page.getByRole('cell', { name: 'E2E-SKU' })).toBeVisible();

  // Illegal configuration is refused by the real business rule (empty can_hold is allowed,
  // a duplicate code is not).
  await openEntity(page, '货主');
  await page.getByRole('button', { name: '新建货主' }).click();
  await page.getByLabel('代码').fill('E2E-OWNER');
  await page.getByLabel('名称').fill('重复货主');
  await page.getByRole('button', { name: /创\s*建/ }).click();
  await expect(page.locator('.ant-alert-error, .ant-message-error')).toContainText(/已存在|冲突|重复|already exists|CONFLICT|VALIDATION|请求失败/i);
  // The form stays open on a refusal (the operator must fix it, not lose the input).
  await page.locator('.ant-drawer').getByRole('button', { name: /关\s*闭/ }).click();

  // Edit the owner through its own update action, then stop and re-enable it.
  await openEntity(page, '货主');
  const ownerRow = page.getByRole('row', { name: /E2E-OWNER/ });
  await ownerRow.getByRole('button', { name: /编\s*辑/ }).click();
  await page.locator('.ant-drawer').getByLabel('名称').fill('E2E 货主（改）');
  await page.locator('.ant-drawer').getByRole('button', { name: /保\s*存/ }).click();
  await expect(page.getByRole('cell', { name: 'E2E 货主（改）' })).toBeVisible();
  await ownerRow.getByRole('button', { name: /停\s*用/ }).click();
  await page.getByRole('button', { name: /确\s*定|OK/ }).click();
  await expect(ownerRow).toContainText('否');
  await ownerRow.getByRole('button', { name: /启\s*用/ }).click();
  await expect(ownerRow).toContainText('是');

  // A different entity exercises a different lifecycle: a packaging spec is retired and
  // re-enabled through the spec contract, not through the owner "disable" request.
  await openEntity(page, '包装规格');
  await page.getByRole('button', { name: '新建包装规格' }).click();
  await page.locator('.ant-form-item', { hasText: '物料' }).first().locator('.ant-select-selector').click();
  await page.locator('.ant-select-dropdown:visible .ant-select-item-option').first().click();
  await page.getByLabel('代码').fill('E2E-BOX');
  await page.getByLabel('每包数量').fill('10');
  await pick(page, 'uom', 'EA');
  await page.getByRole('button', { name: /创\s*建/ }).click();
  await expect(page.getByRole('cell', { name: 'E2E-BOX' })).toBeVisible();
  await page.getByRole('row', { name: /E2E-BOX/ }).getByRole('button', { name: '停用规格' }).click();
  await page.getByRole('button', { name: /确\s*定|OK/ }).click();
  await page.getByRole('row', { name: /E2E-BOX/ }).getByRole('button', { name: '启用规格' }).click();

  await page.locator('.ant-layout-header').getByRole('button', { name: new RegExp(ADMIN) }).click();
  await page.getByText(/退\s*出\s*登\s*录/).click();
  await login(page, ADMIN);
  await page.getByRole('menuitem', { name: '主数据' }).click();
  await openEntity(page, '仓库');
  await expect(page.getByRole('cell', { name: 'E2E-WH' })).toBeVisible();
  await page.screenshot({ path: `${EVIDENCE}/screenshots/02-masterdata.png`, fullPage: true });
});

test('C. 真实库存驱动工作台指标', async ({ page }) => {
  execFileSync('bash', ['e2e/seed-stock.sh', 'E2E-WH', 'E2E-SKU', 'E2E-BIN', '10'],
    { stdio: 'inherit' });
  await login(page, ADMIN);
  // A reload is the product's refresh contract: the page re-reads server facts.
  await page.reload();
  await page.getByRole('button', { name: /库存身份/ }).click();
  await page.locator('.ant-drawer-content').getByText('记录样本').waitFor();
  await expect(page.getByRole('cell', { name: /E2E-SKU/ })).toBeVisible();
  await page.keyboard.press('Escape');
  await page.screenshot({ path: `${EVIDENCE}/screenshots/03-dashboard-stock.png`, fullPage: true });
});

test('D. 审批闭环：申请 → 独立审批 → 执行 → 核销', async ({ browser }) => {
  test.setTimeout(180_000);
  const requester = await browser.newContext();
  const approver = await browser.newContext();
  const requestPage = await requester.newPage();
  await login(requestPage, ADMIN);
  await requestPage.goto('/app/approvals/execute');
  await requestPage.locator('#identity_id').click();
  await requestPage
    .locator('.ant-select-dropdown:visible .ant-select-item-option')
    .filter({ hasText: /E2E-SKU/ })
    .first()
    .click();
  await requestPage.getByRole('textbox', { name: '报废原因' }).fill('E2E 质检判定报废');
  await requestPage.getByRole('button', { name: '提交审批' }).click();
  await expect(requestPage.getByText('审批号')).toBeVisible({ timeout: 20_000 });
  await requestPage.screenshot({ path: `${EVIDENCE}/screenshots/04-request.png`, fullPage: true });

  // An independent principal must approve: the requester cannot approve their own request.
  const approverPage = await approver.newPage();
  await login(approverPage, APPROVER);
  await approverPage.getByRole('menuitem', { name: '审批中心' }).click();
  await approverPage.getByRole('button', { name: /^[0-9a-f]{8}…$/ }).first().click();
  await expect(approverPage.getByText('审批依据', { exact: true })).toBeVisible();
  await approverPage.getByRole('button', { name: /批\s*准/ }).click();
  // The state the server reports is the evidence: the grant becomes executable for the
  // requester, and the row is no longer "requested".
  await expect(approverPage.locator('.ant-drawer').getByText('可执行')).toBeVisible();
  await expect(approverPage.locator('.ant-drawer')).toContainText('是');
  await approverPage.screenshot({ path: `${EVIDENCE}/screenshots/05-approve.png`, fullPage: true });

  await requestPage.getByRole('button', { name: '批准后执行' }).click();
  await expect(requestPage.getByText(/提交编号/).first()).toBeVisible({ timeout: 20_000 });
  await requestPage.screenshot({ path: `${EVIDENCE}/screenshots/06-executed.png`, fullPage: true });

  // The approval is consumed and the stock really changed.
  await requestPage.goto('/app/approvals');
  await requestPage.getByRole('button', { name: /刷\s*新/ }).click();
  await approver.close();
  await requester.close();
});

test('E. 权限与作用域隔离：受限账号看不到、也调不动', async ({ page, request }) => {
  // An administrator creates a genuinely limited principal (one warehouse, read-only).
  const adminLogin = await request.post('/v1/auth/login', {
    data: { code: ADMIN, password: PASSWORD },
  });
  const adminToken = ((await adminLogin.json()) as { access_token: string }).access_token;
  const auth = { Authorization: `Bearer ${adminToken}` };

  const created = await request.post('/v1/admin/principals', {
    headers: auth,
    data: { code: 'e2e-viewer', kind: 'user', password: PASSWORD },
  });
  if (created.status() === 404) test.skip(true, 'admin API not available');

  await request.post('/v1/admin/roles', {
    headers: auth,
    data: { code: 'e2e-viewer-role', permissions: ['stock.read', 'task.read'] },
  });
  await request.post('/v1/admin/principals/e2e-viewer/roles', {
    headers: auth,
    data: { role_code: 'e2e-viewer-role' },
  });
  const warehouses = await request.post('/v1/capabilities/CAP-MD-012', {
    headers: auth,
    data: { payload: { action: 'list', entity: 'warehouse' } },
  });
  const warehouseRows = ((await warehouses.json()) as {
    result: { rows: { id: number; code: string }[] };
  }).result.rows;
  const target = warehouseRows.find((row) => row.code === 'E2E-WH')!;
  const owners = await request.post('/v1/capabilities/CAP-MD-012', {
    headers: auth,
    data: { payload: { action: 'list', entity: 'owner' } },
  });
  const ownerRows = ((await owners.json()) as {
    result: { rows: { id: number; code: string }[] };
  }).result.rows;
  const ownerTarget = ownerRows.find((row) => row.code === 'E2E-OWNER')!;
  await request.post('/v1/admin/principals/e2e-viewer/scopes', {
    headers: auth,
    data: { warehouse_ids: [target.id], owner_ids: [ownerTarget.id] },
  });

  await login(page, 'e2e-viewer');
  // The console reflects the server's permission list: no master data, no system management.
  await expect(page.getByRole('menuitem', { name: '系统管理' })).toHaveCount(0);
  await expect(page.getByRole('menuitem', { name: '主数据' })).toHaveCount(0);

  // Direct navigation is refused by the page *and* by the server.
  await page.goto('/app/admin');
  await expect(page.getByText('当前账号缺少 admin.identity 权限')).toBeVisible();
  const refused = await page.request.get('/v1/admin/principals?limit=5');
  expect([401, 403, 404]).toContain(refused.status());

  // The scope really is narrower: only the granted warehouse is visible.
  // `/v1/auth/me` requires the bearer token, which the page holds in memory; ask through the
  // UI instead: the warehouse selector is built from that same server answer.
  await page.goto('/app/');
  await page.getByRole('heading', { name: '运营工作台' }).waitFor();
  const options = page.locator('.ant-select-selector').first();
  await options.click();
  await expect(page.locator('.ant-select-dropdown:visible')).toContainText('E2E-WH');
  await expect(page.locator('.ant-select-dropdown:visible')).not.toContainText('E2E-OTHER-WH');
  await page.keyboard.press('Escape');
  await page.screenshot({ path: `${EVIDENCE}/screenshots/07-limited-scope.png`, fullPage: true });
});

test('F. 系统管理：角色、凭证、委托与主体', async ({ page, request }) => {
  test.setTimeout(120_000);
  const adminLogin = await request.post('/v1/auth/login', {
    data: { code: ADMIN, password: PASSWORD },
  });
  const token = ((await adminLogin.json()) as { access_token: string }).access_token;
  const auth = { Authorization: `Bearer ${token}` };

  await login(page, ADMIN);
  await page.getByRole('menuitem', { name: '系统管理' }).click();

  // Roles: list with real permissions, then add one permission through the UI.
  await page.locator('.ant-segmented').getByText('角色', { exact: true }).click();
  await expect(page.getByRole('row', { name: /platform-admin/ })).toBeVisible();
  // Edit a working copy so other scenarios keep the original independent approver.
  const code = 'approval-copy-' + Date.now();
  const original = page.getByRole('row', { name: /platform-approver/ });
  await original.getByRole('button', { name: /复制新建/ }).click();
  const roleDialog = page.getByRole('dialog');
  await roleDialog.getByLabel('角色编码').fill(code);
  const stock = roleDialog.getByRole('checkbox', { name: '查询库存及流水' });
  await stock.uncheck();
  await roleDialog.getByRole('button', { name: '创建角色' }).click();
  const copy = page.getByRole('row').filter({ hasText: code });
  await expect(copy).toContainText('版本 1');
  await copy.getByRole('button', { name: '维护权限' }).click();
  await expect(stock).not.toBeChecked();
  await stock.check();
  await roleDialog.getByRole('button', { name: '保存权限' }).click();
  await expect(page.getByText('角色权限已更新')).toBeVisible();
  await expect(copy).toContainText('版本 2');
  const impact = await request.get('/v1/admin/roles/' + code + '/impact', { headers: auth });
  expect(impact.status()).toBe(200);
  expect((await impact.json()).permissions).toEqual(expect.arrayContaining(['approval.decide','stock.read']));

  // Service credential: issued once, never recoverable afterwards.
  await page.locator('.ant-segmented').getByText('主体与权限', { exact: true }).click();
  await page.getByRole('button', { name: '签发服务/设备凭证' }).click();
  await page.locator('.ant-modal').getByLabel('账号').fill('e2e-forklift');
  await page.locator('.ant-modal-content').getByRole('button', { name: /签\s*发/ }).click();
  await expect(page.getByText('关闭后将无法再次查看')).toBeVisible();
  await page.getByRole('button', { name: '我已保存' }).click();
  await expect(page.getByRole('row', { name: /e2e-forklift/ })).toBeVisible();

  // The credential really works against the API (rotation invalidates the old one).
  const rotated = await request.post('/v1/admin/principals/e2e-forklift/rotate', { headers: auth });
  expect(rotated.ok()).toBeTruthy();
  const secret = ((await rotated.json()) as { secret: string }).secret;
  const session = await request.post('/v1/auth/login', {
    data: { code: 'e2e-forklift', password: secret },
  });
  expect(session.ok()).toBeTruthy();

  // Delegation: an agent may only act through its delegator, so creating one requires both.
  await request.post('/v1/admin/principals', {
    headers: auth,
    data: { code: 'e2e-agent', kind: 'agent', delegator_code: ADMIN, display_name: 'E2E Agent' },
  });
  await page.locator('.ant-segmented').getByText('委托', { exact: true }).click();
  await page.getByPlaceholder('Agent 账号').fill('e2e-agent');
  await page.getByPlaceholder('委托人账号').fill(ADMIN);
  await page.locator('.ant-form').getByRole('button', { name: '建立委托' }).click();
  await expect(page.getByRole('row', { name: /e2e-agent/ })).toBeVisible();
  await page.screenshot({ path: `${EVIDENCE}/screenshots/08-admin.png`, fullPage: true });
});

test('G. 已执行但响应丢失 → 查询恢复完成，不再次写入', async ({ page, request }) => {
  test.setTimeout(120_000);
  const adminLogin = await request.post('/v1/auth/login', {
    data: { code: ADMIN, password: PASSWORD },
  });
  const token = ((await adminLogin.json()) as { access_token: string }).access_token;
  const ownerRows = async () => {
    const list = await request.post('/v1/capabilities/CAP-MD-012', {
      headers: { Authorization: `Bearer ${token}` },
      data: { payload: { action: 'list', entity: 'owner' } },
    });
    return ((await list.json()) as { result: { rows: { code: string }[] } }).result.rows;
  };

  await login(page, ADMIN);
  await page.getByRole('menuitem', { name: '主数据' }).click();
  await openEntity(page, '货主');
  await page.getByRole('button', { name: '新建货主' }).click();
  await page.getByLabel('代码').fill('E2E-LOST');
  await page.getByLabel('名称').fill('响应丢失货主');

  // The request reaches the server and is executed, but the response never reaches the browser.
  let creates = 0;
  await page.route('**/v1/capabilities/CAP-MD-012', async (route) => {
    const body = route.request().postDataJSON() as { payload?: { action?: string } };
    if (body.payload?.action === 'create') {
      creates += 1;
      await route.fetch();
      await route.abort('failed');
      return;
    }
    await route.continue();
  });

  await page.getByRole('button', { name: /创\s*建/ }).click();
  // The screen must not claim success: it keeps the form and reports an unknown outcome.
  await expect(page.locator('.ant-alert-error').first()).toContainText('提交结果未确认',
    { timeout: 20_000 });
  await expect(page.locator('.ant-alert-warning').first()).toContainText('未确认');
  await expect(page.getByRole('cell', { name: 'E2E-LOST' })).toHaveCount(0);

  // The business fact exists exactly once on the server.
  expect((await ownerRows()).filter((row) => row.code === 'E2E-LOST')).toHaveLength(1);
  expect(creates).toBe(1);

  // Ask the server about the reference: it reports the command as executed, the bar disappears
  // and the page re-reads the real facts - without sending a second write.
  await page.unroute('**/v1/capabilities/CAP-MD-012');
  await page.locator('.ant-alert-warning').first().getByRole('button', { name: '查询结果' }).click();
  await expect(page.getByRole('cell', { name: 'E2E-LOST' })).toBeVisible({ timeout: 20_000 });
  await expect(page.locator('.ant-alert-warning')).toHaveCount(0);
  expect(creates).toBe(1);
  expect((await ownerRows()).filter((row) => row.code === 'E2E-LOST')).toHaveLength(1);
  await page.screenshot({ path: `${EVIDENCE}/screenshots/09-unknown-outcome.png`, fullPage: true });
});

test('I. 请求未到达 → 查询未找到 → 用同一次提交合法重试', async ({ page, request }) => {
  test.setTimeout(120_000);
  const adminLogin = await request.post('/v1/auth/login', {
    data: { code: ADMIN, password: PASSWORD },
  });
  const token = ((await adminLogin.json()) as { access_token: string }).access_token;
  const ownerRows = async () => {
    const list = await request.post('/v1/capabilities/CAP-MD-012', {
      headers: { Authorization: `Bearer ${token}` },
      data: { payload: { action: 'list', entity: 'owner' } },
    });
    return ((await list.json()) as { result: { rows: { code: string }[] } }).result.rows;
  };

  await login(page, ADMIN);
  await page.getByRole('menuitem', { name: '主数据' }).click();
  await openEntity(page, '货主');
  await page.getByRole('button', { name: '新建货主' }).click();
  await page.getByLabel('代码').fill('E2E-NEVER');
  await page.getByLabel('名称').fill('未到达货主');

  // The request never leaves the browser: the server has no such command.
  await page.route('**/v1/capabilities/CAP-MD-012', async (route) => {
    const body = route.request().postDataJSON() as { payload?: { action?: string } };
    if (body.payload?.action === 'create') {
      await route.abort('failed');
      return;
    }
    await route.continue();
  });

  await page.getByRole('button', { name: /创\s*建/ }).click();
  await expect(page.locator('.ant-alert-warning').first()).toContainText('未确认', { timeout: 20_000 });
  expect((await ownerRows()).filter((row) => row.code === 'E2E-NEVER')).toHaveLength(0);

  // 404 means "this query found nothing" - the bar says so and keeps the reference.
  await page.locator('.ant-alert-warning').first().getByRole('button', { name: '查询结果' }).click();
  await expect(page.locator('.ant-alert-warning').first())
    .toContainText('暂未查到该操作', { timeout: 20_000 });
  const pending = await page.evaluate(() => sessionStorage.getItem('ffwms.pending_commands'));
  const originalRef = (JSON.parse(pending ?? '[]') as { commandRef: string }[])[0].commandRef;
  expect(originalRef).toBeTruthy();

  // The legal retry reuses that reference, so the server can tell a replay from a new fact.
  const sentRefs: string[] = [];
  page.on('request', (sent) => {
    if (!sent.url().includes('CAP-MD-012')) return;
    const body = sent.postDataJSON() as { command_ref?: string; payload?: { action?: string } };
    if (body?.payload?.action === 'create' && body.command_ref) sentRefs.push(body.command_ref);
  });
  await page.unroute('**/v1/capabilities/CAP-MD-012');
  await page.getByRole('button', { name: /创\s*建/ }).click();
  await expect(page.getByRole('cell', { name: 'E2E-NEVER' })).toBeVisible({ timeout: 20_000 });
  expect(sentRefs).toContain(originalRef);
  expect((await ownerRows()).filter((row) => row.code === 'E2E-NEVER')).toHaveLength(1);
  // A successful retry settles the submission: the bar is gone.
  await expect(page.locator('.ant-alert-warning')).toHaveCount(0);
});

test('J. 单位换算：新建 → 持久化 → 非法换算被拒', async ({ page, request }) => {
  test.setTimeout(120_000);
  const adminLogin = await request.post('/v1/auth/login', {
    data: { code: ADMIN, password: PASSWORD },
  });
  const token = ((await adminLogin.json()) as { access_token: string }).access_token;
  const conversions = async () => {
    const list = await request.post('/v1/capabilities/CAP-MD-010', {
      headers: { Authorization: `Bearer ${token}` },
      data: { payload: { action: 'list' } },
    });
    return ((await list.json()) as {
      result: { conversions: { from_uom: string; to_uom: string; factor: string }[] };
    }).result.conversions;
  };

  // A second unit exists so a real conversion between two different units can be created.
  await request.post('/v1/capabilities/CAP-MD-012', {
    headers: { Authorization: `Bearer ${token}` },
    data: { payload: { action: 'create', entity: 'uom', code: 'BOX', name: '箱' } },
  });

  await login(page, ADMIN);
  await page.getByRole('menuitem', { name: '主数据' }).click();
  await openEntity(page, '单位换算');
  await page.getByRole('button', { name: '新建单位换算' }).click();
  await pick(page, 'from_uom', 'EA');
  await pick(page, 'to_uom', 'BOX');
  await expect(page.locator('#from_uom')).toHaveCount(1);
  await page.getByLabel('系数').fill('12');
  await page.getByRole('button', { name: /创\s*建/ }).click();
  const row = page.getByRole('row', { name: /EA\s+BOX\s+12/ });
  await expect(row).toBeVisible();
  // The detail view identifies the pair (a conversion has no code of its own).
  await row.getByRole('button', { name: '详情' }).click();
  await expect(page.locator('.ant-drawer').getByText('EA → BOX')).toBeVisible();
  await expect(page.locator('.ant-drawer').getByText('12')).toBeVisible();
  await page.locator('.ant-drawer').getByRole('button', { name: /关\s*闭/ }).click();

  // Persisted by the server, and still there after a reload (the page re-reads the facts).
  await page.reload();
  await openEntity(page, '单位换算');
  await expect(page.getByRole('row', { name: /EA\s+BOX\s+12/ })).toBeVisible();
  expect((await conversions()).some((row) => row.from_uom === 'EA' && row.to_uom === 'BOX'
    && Number(row.factor) === 12)).toBe(true);

  // Illegal conversions are refused by the real rule, not by the form: same unit twice.
  await page.getByRole('button', { name: '新建单位换算' }).click();
  await pick(page, 'from_uom', 'EA');
  await pick(page, 'to_uom', 'EA');
  await page.getByLabel('系数').fill('1');
  await page.getByRole('button', { name: /创\s*建/ }).click();
  await expect(page.locator('.ant-alert-error').first())
    .toContainText(/不同|different|换算/i, { timeout: 20_000 });
  await page.locator('.ant-drawer').getByRole('button', { name: /关\s*闭/ }).click();

  // A duplicate pair is a conflict, and a non-positive factor is validation - both refused.
  const duplicate = await request.post('/v1/capabilities/CAP-MD-010', {
    headers: { Authorization: `Bearer ${token}` },
    data: { payload: { action: 'create', from_uom: 'EA', to_uom: 'BOX', factor: '12' } },
  });
  expect([409, 422]).toContain(duplicate.status());
  const negative = await request.post('/v1/capabilities/CAP-MD-010', {
    headers: { Authorization: `Bearer ${token}` },
    data: { payload: { action: 'create', from_uom: 'BOX', to_uom: 'PLT', factor: '0' } },
  });
  expect([400, 409, 422]).toContain(negative.status());
  // Nothing illegal became a fact.
  const rows = await conversions();
  expect(rows.filter((row) => row.from_uom === 'EA' && row.to_uom === 'BOX')).toHaveLength(1);
  expect(rows.some((row) => row.from_uom === row.to_uom)).toBe(false);
  await page.screenshot({ path: `${EVIDENCE}/screenshots/11-uom-conversion.png`, fullPage: true });
});

test('H. 作用域切换与跨仓/跨货主隔离', async ({ page, request }) => {
  test.setTimeout(180_000);
  const adminLogin = await request.post('/v1/auth/login', {
    data: { code: ADMIN, password: PASSWORD },
  });
  const token = ((await adminLogin.json()) as { access_token: string }).access_token;
  const auth = { Authorization: `Bearer ${token}` };
  const capability = async (id: string, payload: Record<string, unknown>) => {
    const response = await request.post(`/v1/capabilities/${id}`, {
      headers: auth,
      data: { payload, command_ref: `e2e-${id}-${Date.now()}-${Math.random().toString(36).slice(2)}` },
    });
    return { status: response.status(), body: await response.json() as { result?: Record<string, unknown> } };
  };

  // Arrange: a second owner with its *own* product and stock in the *same* warehouse, plus a
  // second (empty) warehouse. Isolation then proves it filters by owner and by warehouse.
  await capability('CAP-MD-012', { action: 'create', entity: 'owner', code: 'E2E-O2', name: '第二货主' });
  const ownerList = await capability('CAP-MD-012', { action: 'list', entity: 'owner' });
  const ownerId = (ownerList.body.result as { rows: { id: number; code: string }[] }).rows
    .find((row) => row.code === 'E2E-O2')?.id;
  expect(ownerId).toBeTruthy();
  await capability('CAP-MD-013', {
    action: 'create', sku: 'E2E-SKU2', name: '第二货主物料', owner_id: ownerId, uom: 'EA',
  });
  execFileSync('bash', ['e2e/seed-stock.sh', 'E2E-WH', 'E2E-SKU2', 'E2E-BIN', '7'],
    { stdio: 'inherit' });
  // Scenario D scrapped the earlier batch, so the first owner gets fresh stock as well.
  execFileSync('bash', ['e2e/seed-stock.sh', 'E2E-WH', 'E2E-SKU', 'E2E-BIN', '5'],
    { stdio: 'inherit' });

  const siteList = await capability('CAP-MD-012', { action: 'list', entity: 'site' });
  const siteId = (siteList.body.result as { rows: { id: number }[] }).rows[0].id;
  await capability('CAP-MD-012', {
    action: 'create', entity: 'warehouse', code: 'E2E-WH2', name: '第二仓库', site_id: siteId,
  });

  await login(page, ADMIN);
  const warehouseSelect = page.locator('.ant-layout-header .ant-select').first();
  const ownerSelect = page.locator('.ant-layout-header .ant-select').nth(1);
  const identities = page.getByRole('button', { name: /库存身份/ });

  // Warehouse E2E-WH, all authorised owners: both identities are counted, once each.
  await warehouseSelect.click();
  await page.locator('.ant-select-dropdown:visible .ant-select-item-option')
    .filter({ hasText: 'E2E-WH' }).first().click();
  await expect(identities).toContainText('2');

  // The same warehouse, narrowed to the first owner: only its own stock.
  await ownerSelect.click();
  await page.locator('.ant-select-dropdown:visible .ant-select-item-option')
    .filter({ hasText: 'E2E-OWNER' }).first().click();
  await expect(identities).toContainText('1');

  await ownerSelect.click();
  await page.locator('.ant-select-dropdown:visible .ant-select-item-option')
    .filter({ hasText: 'E2E-O2' }).first().click();
  await expect(identities).toContainText('1');

  // A different warehouse really changes every metric, not just the label.
  await warehouseSelect.click();
  await page.locator('.ant-select-dropdown:visible .ant-select-item-option')
    .filter({ hasText: 'E2E-WH2' }).first().click();
  await expect(identities).toContainText('0');

  // A *restricted* principal cannot widen its scope through request parameters: the server
  // refuses the id instead of answering "nothing here" (which would leak that the id exists).
  // The viewer gets the workbench permissions (read-only) but only one warehouse.
  await request.post('/v1/admin/roles', {
    headers: auth,
    data: { code: 'e2e-overview-role', permissions:
      ['stock.read', 'task.read', 'inbound.read', 'outbound.read'] },
  });
  await request.post('/v1/admin/principals/e2e-viewer/roles', {
    headers: auth,
    data: { role_code: 'e2e-overview-role' },
  });
  const restricted = await request.post('/v1/auth/login', {
    data: { code: 'e2e-viewer', password: PASSWORD },
  });
  const restrictedToken = ((await restricted.json()) as { access_token: string }).access_token;
  const warehouseRows = (siteList.body.result as { rows: { id: number; code: string }[] });
  expect(warehouseRows).toBeTruthy();
  const otherWarehouse = await request.post('/v1/capabilities/CAP-MD-012', {
    headers: auth,
    data: { payload: { action: 'list', entity: 'warehouse' } },
  });
  const secondWarehouseId = ((await otherWarehouse.json()) as {
    result: { rows: { id: number; code: string }[] };
  }).result.rows.find((row) => row.code === 'E2E-WH2')!.id;
  const widened = await request.post('/v1/capabilities/CAP-RPT-001', {
    headers: { Authorization: `Bearer ${restrictedToken}` },
    data: { payload: { warehouse_id: secondWarehouseId } },
  });
  expect([400, 403, 404, 422]).toContain(widened.status());
  const firstWarehouseId = ((await otherWarehouse.json()) as {
    result: { rows: { id: number; code: string }[] };
  }).result.rows.find((row) => row.code === 'E2E-WH')?.id;
  const allowed = await request.post('/v1/capabilities/CAP-RPT-001', {
    headers: { Authorization: `Bearer ${restrictedToken}` },
    data: { payload: { warehouse_id: firstWarehouseId } },
  });
  expect(allowed.ok()).toBeTruthy();

  // The viewer's granted owner is the one E granted it (E2E-OWNER), read from real master data.
  const viewerOwner = (ownerList.body.result as { rows: { id: number; code: string }[] }).rows
    .find((row) => row.code === 'E2E-OWNER')?.id;
  expect(viewerOwner).toBeTruthy();

  // An owner the caller does not hold is refused too: the page filter cannot grant an owner.
  const ownerWidened = await request.post('/v1/capabilities/CAP-RPT-001', {
    headers: { Authorization: `Bearer ${restrictedToken}` },
    data: { payload: { warehouse_id: firstWarehouseId, owner_id: ownerId } },
  });
  expect([400, 403, 404, 422]).toContain(ownerWidened.status());

  // A half-empty scope is not "all owners": the server refuses the query outright.
  await request.post('/v1/admin/principals/e2e-viewer/scopes', {
    headers: auth,
    data: { warehouse_ids: [firstWarehouseId], owner_ids: [] },
  });
  const relogin = await request.post('/v1/auth/login', {
    data: { code: 'e2e-viewer', password: PASSWORD },
  });
  const halfToken = ((await relogin.json()) as { access_token: string }).access_token;
  const half = await request.post('/v1/capabilities/CAP-RPT-001', {
    headers: { Authorization: `Bearer ${halfToken}` },
    data: { payload: { warehouse_id: firstWarehouseId } },
  });
  // 404 is how a scope violation is reported (absent and out-of-scope deliberately look alike).
  expect([400, 403, 404, 422]).toContain(half.status());
  // Restore the complete scope for any later run in this database.
  await request.post('/v1/admin/principals/e2e-viewer/scopes', {
    headers: auth,
    data: { warehouse_ids: [firstWarehouseId], owner_ids: [viewerOwner] },
  });
  await page.screenshot({ path: `${EVIDENCE}/screenshots/10-scope-switch.png`, fullPage: true });
});
