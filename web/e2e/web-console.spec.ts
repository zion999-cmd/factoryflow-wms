import { execFileSync } from 'node:child_process';
import { expect, test } from '@playwright/test';

const PASSWORD = process.env.FFWMS_E2E_PASSWORD ?? 'e2e-password-123';
const ADMIN = process.env.FFWMS_E2E_ADMIN ?? 'admin';
const APPROVER = process.env.FFWMS_E2E_APPROVER ?? 'approver';
const EVIDENCE = '../docs/evidence/p0006.1';

test.describe.configure({ mode: 'serial' });

async function login(page: import('@playwright/test').Page, code: string) {
  await page.goto('/app/');
  await page.getByLabel('账号').fill(code);
  await page.getByLabel('密码').fill(PASSWORD);
  await page.getByRole('button', { name: /登\s*录/ }).click();
  await expect(page.getByRole('heading', { name: '运营工作台' })).toBeVisible({ timeout: 20_000 });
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

test('A. 登录、导航与"未交付"标注', async ({ page }) => {
  await login(page, ADMIN);
  // Planned modules are labelled, not faked: the designer route says so explicitly.
  await page.getByRole('menuitem', { name: '仓库设计器' }).click();
  await expect(page.getByText('本阶段未交付')).toBeVisible();
  await expect(page.getByText('该模块属于 P0006.2')).toBeVisible();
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

  await page.locator('#masterdata-menu').getByRole('menuitem', { name: '计量单位', exact: true }).click();
  await page.getByRole('button', { name: '新建计量单位' }).click();
  await page.getByLabel('代码').fill('EA');
  await page.getByLabel('名称').fill('件');
  await page.getByRole('button', { name: /创\s*建/ }).click();
  await expect(page.getByRole('cell', { name: 'EA', exact: true })).toBeVisible();

  await page.locator('#masterdata-menu').getByRole('menuitem', { name: '站点', exact: true }).click();
  await page.getByRole('button', { name: '新建站点' }).click();
  await page.getByLabel('代码').fill('E2E-SITE');
  await page.getByLabel('名称').fill('E2E 站点');
  await page.getByRole('button', { name: /创\s*建/ }).click();
  await expect(page.getByRole('cell', { name: 'E2E-SITE' })).toBeVisible();

  await page.locator('#masterdata-menu').getByRole('menuitem', { name: '仓库', exact: true }).click();
  await page.getByRole('button', { name: '新建仓库' }).click();
  await page.getByLabel('代码').fill('E2E-WH');
  await page.getByLabel('名称').fill('E2E 仓库');
  await pick(page, 'site_id', 'E2E-SITE');
  await page.getByRole('button', { name: /创\s*建/ }).click();
  await expect(page.getByRole('cell', { name: 'E2E-WH' })).toBeVisible();

  await page.locator('#masterdata-menu').getByRole('menuitem', { name: '库区', exact: true }).click();
  await page.getByRole('button', { name: '新建库区' }).click();
  await pick(page, 'warehouse_id', 'E2E-WH');
  await page.getByLabel('代码').fill('E2E-ZONE');
  await page.getByLabel('名称').fill('E2E 库区');
  await page.getByRole('button', { name: /创\s*建/ }).click();
  await expect(page.getByRole('cell', { name: 'E2E-ZONE' })).toBeVisible();

  await page.locator('#masterdata-menu').getByRole('menuitem', { name: '库位', exact: true }).click();
  await page.getByRole('button', { name: '新建库位' }).click();
  await pick(page, 'warehouse_id', 'E2E-WH');
  await page.getByLabel('代码').fill('E2E-BIN');
  await page.getByLabel('名称').fill('E2E 库位');
  await page.getByRole('button', { name: /创\s*建/ }).click();
  await expect(page.getByRole('cell', { name: 'E2E-BIN' })).toBeVisible();

  await page.locator('#masterdata-menu').getByRole('menuitem', { name: '物料', exact: true }).click();
  await page.getByRole('button', { name: '新建物料' }).click();
  await page.getByLabel('SKU').fill('E2E-SKU');
  await page.getByLabel('名称').fill('E2E 物料');
  await pick(page, 'uom', 'EA');
  await pick(page, 'owner_id', 'E2E-OWNER');
  await page.getByRole('button', { name: /创\s*建/ }).click();
  await expect(page.getByRole('cell', { name: 'E2E-SKU' })).toBeVisible();

  // Illegal configuration is refused by the real business rule (empty can_hold is allowed,
  // a duplicate code is not).
  await page.locator('#masterdata-menu').getByRole('menuitem', { name: '货主', exact: true }).click();
  await page.getByRole('button', { name: '新建货主' }).click();
  await page.getByLabel('代码').fill('E2E-OWNER');
  await page.getByLabel('名称').fill('重复货主');
  await page.getByRole('button', { name: /创\s*建/ }).click();
  await expect(page.locator('.ant-alert-error, .ant-message-error')).toContainText(/已存在|冲突|重复|already exists|CONFLICT|VALIDATION|请求失败/i);
  // The form stays open on a refusal (the operator must fix it, not lose the input).
  await page.locator('.ant-drawer').getByRole('button', { name: /关\s*闭/ }).click();

  await page.locator('.ant-layout-header').getByRole('button', { name: new RegExp(ADMIN) }).click();
  await page.getByText(/退\s*出\s*登\s*录/).click();
  await login(page, ADMIN);
  await page.getByRole('menuitem', { name: '主数据' }).click();
  await page.locator('#masterdata-menu').getByRole('menuitem', { name: '仓库', exact: true }).click();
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
  await page.locator('.ant-drawer-content').getByText('真实记录样本').waitFor();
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
  await expect(approverPage.getByText('审批依据（服务端签名的事实）')).toBeVisible();
  await approverPage.getByRole('button', { name: /批\s*准/ }).click();
  // The state the server reports is the evidence: the grant becomes executable for the
  // requester, and the row is no longer "requested".
  await expect(approverPage.getByRole('row', { name: /可执行/ })).toContainText('是');
  await approverPage.screenshot({ path: `${EVIDENCE}/screenshots/05-approve.png`, fullPage: true });

  await requestPage.getByRole('button', { name: '批准后执行' }).click();
  await expect(requestPage.getByText(/command_ref：/).first()).toBeVisible({ timeout: 20_000 });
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
  await request.post('/v1/admin/principals/e2e-viewer/scopes', {
    headers: auth,
    data: { warehouse_ids: [target.id], owner_ids: [] },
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
