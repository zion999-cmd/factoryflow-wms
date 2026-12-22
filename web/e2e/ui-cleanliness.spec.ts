/**
 * Product-surface audit: the shipped UI must read as a warehouse product, not as a project.
 *
 * This walks every delivered screen, reads the rendered text and fails if any engineering trace
 * reaches the screen: proposal numbers, capability ids, stage words, delivery states, or the
 * workflow tags the project uses internally. It also checks the login screen, which a visitor
 * sees before any business data.
 */
import { expect, test } from '@playwright/test';
import { login, token } from './support/console';

const EVIDENCE = process.env.FFWMS_EVIDENCE
  ? `../docs/evidence/${process.env.FFWMS_EVIDENCE}` : '../docs/evidence/p0006.3/clean';

/** Anything here would be a development artefact leaking into the product. */
const FORBIDDEN = [
  /P000\d(?:\.\d)?/,            // proposal numbers
  /\bCAP-[A-Z]{2,4}-\d{3}\b/,   // capability ids
  /本阶段/, /阶段交付/, /验收/, /契约/, /CHECKPOINT/, /PENDING REVIEW/,
  /\bTODO\b/, /\bFIXME\b/, /\bRP-\d\d\b/, /\bD00\d\d\b/,
  /服务端/, /服务器/,
];

const SCREENS: { path: string; heading: string; shot: string }[] = [
  { path: '/app', heading: '运营工作台', shot: 'dashboard' },
  { path: '/app/alerts', heading: '预警中心', shot: 'alerts' },
  { path: '/app/masterdata', heading: '主数据', shot: 'masterdata' },
  { path: '/app/designer', heading: '仓库设计器', shot: 'designer' },
  { path: '/app/inbound', heading: '入库管理', shot: 'inbound' },
  { path: '/app/inbound/putaway', heading: '上架作业', shot: 'putaway' },
  { path: '/app/inbound/inspection', heading: '待检与质量处置', shot: 'inspection' },
  { path: '/app/inventory', heading: '库存管理', shot: 'inventory' },
  { path: '/app/outbound', heading: '出库管理', shot: 'outbound' },
  { path: '/app/operations', heading: '库内作业', shot: 'operations' },
  { path: '/app/counting', heading: '盘点管理', shot: 'counting' },
  { path: '/app/reverse', heading: '逆向物流', shot: 'reverse' },
  { path: '/app/tasks', heading: '任务中心', shot: 'tasks' },
  { path: '/app/strategy', heading: '策略与优化', shot: 'strategy' },
  { path: '/app/reports', heading: '报表与追溯', shot: 'reports' },
  { path: '/app/approvals', heading: '审批中心', shot: 'approvals' },
  { path: '/app/admin', heading: '系统管理', shot: 'admin' },
  { path: '/app/account/password', heading: '修改密码', shot: 'password' },
];

test('产品界面不出现开发过程痕迹', async ({ page }) => {
  test.setTimeout(180_000);

  const failures: string[] = [];
  page.on('response', response => {
    if (response.status() >= 500) failures.push(new URL(response.url()).pathname);
  });

  // --- the login screen, before any business data exists on the page
  await page.goto('/app');
  await expect(page.getByRole('button', { name: /登\s*录/ })).toBeVisible();
  const loginText = await page.locator('body').innerText();
  for (const pattern of FORBIDDEN) {
    expect(loginText, `login screen matched ${pattern}`).not.toMatch(pattern);
  }
  await page.screenshot({ path: `${EVIDENCE}/login.png`, fullPage: true });

  await login(page);
  await token(page);

  // --- the shell: sidebar, header and footer
  const shell = await page.locator('.ant-layout-sider').innerText();
  expect(shell).not.toMatch(/P000\d/);
  const footer = await page.locator('footer, .ant-layout-content > div:last-child').last()
    .innerText().catch(() => '');
  expect(footer).not.toMatch(/P000\d|本阶段/);
  // no engineering badge survives next to a menu label
  expect(await page.locator('.ant-menu-item .ant-tag').count()).toBe(0);

  // --- every delivered screen
  for (const screen of SCREENS) {
    await page.goto(screen.path);
    await expect(page.getByRole('heading', { name: screen.heading }).first())
      .toBeVisible({ timeout: 20_000 });
    if (screen.path === '/app/strategy') {
      await expect(page.getByText('请先选择仓库，再查看上架策略和推荐库位。')).toBeVisible();
    }
    const text = await page.locator('main, .ffwms-page').first().innerText()
      .catch(async () => page.locator('body').innerText());
    for (const pattern of FORBIDDEN) {
      expect(text, `${screen.path} matched ${pattern}`).not.toMatch(pattern);
    }
    await page.screenshot({ path: `${EVIDENCE}/${screen.shot}.png`, fullPage: true });
  }
  expect(failures).toEqual([]);
});
