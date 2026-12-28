import { execFileSync } from 'node:child_process';
import { expect, test, type Page } from '@playwright/test';
import { buildWarehouse, business, login, searchPick, selectWarehouse, sql, switchUser, token, type Fixture } from './support/console';
import { reviewed } from './support/review';
import { role, staff } from './support/staff';

const evidence = '../docs/evidence/' + (process.env.FFWMS_EVIDENCE ?? 'p0007/integration');
type Data = Record<string, unknown>;

async function issue(page: Page, auth: string, source: string, f: Fixture) {
  const origin = new URL(page.url()).origin;
  const admin = async (path: string, data: Data) => {
    const res = await fetch(origin + '/v1/admin/' + path, { method: 'POST',
      headers: { authorization: 'Bearer ' + auth, 'content-type': 'application/json' }, body: JSON.stringify(data) });
    expect(res.status, path).toBe(200);
    return res.json();
  };
  await role(page, auth, source, source, ['integration.exchange']);
  const { secret } = await admin('service-principals', { code: source, kind: 'service', display_name: '标准对端' });
  await admin('principals/' + source + '/scopes', { warehouse_ids: [f.warehouseId], owner_ids: [f.ownerId] });
  await reviewed(page, auth, 'principals/' + source + '/roles', {role_code:source}, source,'grant');
  return secret as string;
}

function endpoint(state: string, source: string, secret: string, f: Fixture, kind: string) {
  const route = { warehouse_id: f.warehouseId, owner_id: f.ownerId, kind };
  const port = Number(process.env.FFWMS_E2E_PORT ?? 8011);
  return (operation: string, extra: Data = {}) => JSON.parse(execFileSync('../backend/.venv/bin/python',
    ['../tools/integration-peer/peer.py', state], { encoding: 'utf8', timeout: 30000,
      input: JSON.stringify({ port, source, secret, route, operation, ...extra }) }));
}

test('实施岗发布伙伴映射，生产岗核清异步意图，通用对端离线恢复与结果复查', async ({ page }, info) => {
  test.setTimeout(150000);
  await login(page);
  const auth = await token(page);
  const suffix = Date.now().toString(36).slice(-6).toUpperCase();
  const f = await buildWarehouse(page, auth, suffix);
  const source = 'edge' + suffix;
  const manager = 'map' + suffix;
  const clerk = 'process' + suffix;
  const secret = await issue(page, auth, source, f);
  const peer = endpoint(info.outputPath('peer.db'), source, secret, f, 'production');
  for (const code of [manager, clerk]) {
    await role(page, auth, code, code, ['stock.read', 'production.read', 'integration.read',
      ...(code === manager ? ['integration.configure'] : ['integration.process', 'production.write'])]);
    await staff(page, auth, code, code, { warehouses: [f.warehouseId], owners: [f.ownerId] });
  }
  const now = new Date().toISOString();
  const owner = 'C3OWN' + suffix;
  const message = { source, target: 'FactoryFlow', schema_version: '1.0', category: 'order', idempotency_key: 'X1',
    reference: '00078', revision: 1, action: 'create', warehouse: f.warehouseCode, owner, correlation_id: 'order-78',
    event: { id: 'plan-01', time: now }, document: { need_by: new Date(Date.now()+86400000).toISOString(),
      station: f.rack.code, custody: 'wms', items: [{ article: f.sku, sequence: '0001', measure: 'EA', demand: '7' }] } };
  const describe = peer('describe');
  expect(describe.catalog.total).toBe(1);
  expect(describe.contract.capability_id).toBe('CAP-IGW-001');
  const main = page.locator('.ffwms-page');
  async function center(code: string) {
    await switchUser(page, code);
    await page.goto('/app/integration');
    await selectWarehouse(page, f.warehouseCode);
    await searchPick(page, main.locator('.ant-select-selector').first(), owner);
  }
  await center(manager);
  await main.getByText('配置路由').click();
  await main.getByRole('button', { name: '设置映射' }).click();
  await main.getByRole('button', { name: '伙伴格式' }).click();
  for (const valid of [true, false]) {
    await main.getByLabel(valid ? '正例文件' : '反例文件').setInputFiles({ name: 'sample.json', mimeType: 'application/json',
      buffer: Buffer.from(JSON.stringify(valid ? message : { ...message, revision: 0 })) });
  }
  await main.getByPlaceholder('变更依据').fill('实施验收');
  await main.getByRole('button', { name: '校验并预览' }).click();
  await expect(main.getByText(/正例通过，反例已拒绝/)).toBeVisible();
  await expect(main.getByText('0001', { exact: true })).toBeVisible();
  await page.screenshot({ path: evidence + '/integration-preview.png', fullPage: true });
  await main.getByRole('button', { name: '确认发布' }).click();
  await expect(main.getByText('当前第 1 版')).toBeVisible();
  const queued = peer('queue', { message });
  const unknown = peer('flush', { lose: true });
  expect(unknown).toEqual({ ref: queued.ref, state: 'unknown' });
  expect(peer('status', { ref: queued.ref }).result.state).toBe('received');
  expect(peer('flush')[0].replayed).toBe(true);
  peer('queue', { message });
  expect(peer('flush')[0].result.duplicate).toBe(true);
  const count = () => sql('select count(*) from production_order where warehouse_id=' + f.warehouseId);
  expect(count()).toBe('0');
  await center(clerk);
  await expect(main.getByText('配置路由')).toHaveCount(0);
  await main.getByRole('button', { name: '查看消息' }).click();
  await main.getByRole('button', { name: '核对消息' }).click();
  await main.getByPlaceholder('处理或复查依据').fill('原单核对一致');
  await main.getByRole('button', { name: '执行本版' }).click();
  await expect(main.getByText('待投递', { exact: true })).toBeVisible();
  expect(count()).toBe('1');
  expect(peer('pull')).toEqual({ new: 1, received: 1 });
  expect(peer('pull')).toEqual({ new: 0, received: 1 });
  expect(peer('ack', { lose: true }).state).toBe('unknown');
  expect(peer('events')[0].confirmed).toBe(false);
  expect(peer('ack').state).toBe('done');
  expect(peer('pull')).toEqual({ new: 0, received: 0 });
  const { event, confirmed } = peer('events')[0];
  expect(confirmed).toBe(true);
  expect(event.causation_id).toBe('plan-01');
  const observed = event.data.feedback;
  expect(observed.state).toBe('draft');
  const check = (version: number) => peer('compare', { event: event.message_id, observed, version }).result.comparison;
  observed.lines[0].issued_qty = '1';
  expect(check(1)).toBe('different');
  await main.getByRole('button', { name: '刷新消息' }).click();
  await expect(main.getByText('投递 2 次 · 结果不一致 · 最近反馈', { exact: true })).toBeVisible();
  await main.getByRole('button', { name: /结果不一致/ }).click();
  await expect(main.getByText('0001 已出账', { exact: true })).toBeVisible();
  observed.lines[0].issued_qty = '0';
  expect(check(2)).toBe('review');
  await main.getByRole('button', { name: '刷新消息' }).click();
  await main.getByPlaceholder('处理或复查依据').fill('已核对原单及零出账');
  await main.getByRole('button', { name: '复查更正结果' }).click();
  await expect(main.getByText('投递 2 次 · 已复查 · 最近反馈', { exact: true })).toBeVisible();
  await page.screenshot({ path: evidence + '/integration-verified.png', fullPage: true });
  expect(count()).toBe('1');
  expect(sql('select count(*) from stock_ledger where warehouse_id=' + f.warehouseId)).toBe('0');
  await page.goto('/app/reports');
  await selectWarehouse(page, f.warehouseCode);
  await page.getByRole('tab', { name: '标准经营指标' }).click();
  const tab = page.getByRole('tabpanel', { name: '标准经营指标' });
  await searchPick(page, tab.locator('.ant-select-selector').first(), owner);
  await tab.locator('.ant-select').filter({ has: page.getByRole('combobox', { name: '报表主题' }) }).click();
  await page.locator('.ant-select-item-option:visible').filter({ hasText: '生产交换' }).click();
  await tab.getByRole('button', { name: '查看明细' }).click();
  await expect(tab.getByRole('row').filter({ hasText: 'plan-01' })).toContainText('比对一致');
  await tab.getByRole('link', { name: '核对消息' }).click();
  await expect(main.getByText('投递 2 次 · 已复查 · 最近反馈', { exact: true })).toBeVisible();
});

test('供应更正先到、分批接收、库存快照与现场设备到位独立核实', async ({ page }, info) => {
  test.setTimeout(180000);
  await login(page);
  const auth = await token(page);
  const suffix = Date.now().toString(36).slice(-6).toUpperCase();
  const f = await buildWarehouse(page, auth, suffix);
  const source = 'erp' + suffix;
  const scope = { warehouse_id: f.warehouseId, owner_id: f.ownerId };
  const secret = await issue(page, auth, source, f);
  const order_no = 'PO' + suffix;
  const order = await business(page, auth, 'CAP-IN-006', { ...scope, order_no, dispatch: true,
    lines: [{ product_id: f.productId, expected_qty: '10', uom: 'EA' }] });
  const exec = (cap: string, data: Data) => business(page, auth, cap, data);
  const envelope = { schema_version: '1.0', source, target: 'FactoryFlow', warehouse: f.warehouseCode,
    owner: 'C3OWN' + suffix, revision: 1, occurred_at: new Date().toISOString(), correlation_id: 'in-' + suffix };
  const due = new Date(Date.now() + 86400000);
  const line = { line_ref: '009', unit: 'EA', material: f.sku };
  const first = { ...envelope, type: 'supply', message_id: 'S1', idempotency_key: 's1', external_ref: '00061',
    action: 'create', data: { expected_at: due.toISOString(), inbound_ref: order_no,
      lines: [{ ...line, expected_qty: '7', inbound_line: '01' }] } };
  const second = { ...first, message_id: 'S2', idempotency_key: 's2', action: 'revise', revision: 2,
    data: { ...first.data, reason: '计划缩减', lines: [{ ...line, expected_qty: '6', inbound_line: '01' }] } };
  const connect = async (message: Data & { type: string }) => {
    const kind = message.type;
    const proposal = { ...scope, peer: source, kind, enabled: true, version: 0, sample: message, mapping: {},
      negative: { ...message, schema_version: 'unknown' } };
    const preview = await exec('CAP-IGW-002', { ...proposal, action: 'preview' });
    await exec('CAP-IGW-003', { ...proposal, action: 'publish', digest: preview.digest, note: '接口核实' });
    return endpoint(info.outputPath(kind + '.db'), source, secret, f, kind);
  };
  const handle = (message: typeof first | typeof second | { message_id: string; type: string },
    version = 1, action = 'process') => exec('CAP-IGW-004', { ...scope, peer: source, kind: message.type, version,
    action, message_id: message.message_id, note: '业务复核' });
  const supply = await connect(first);
  supply('queue', { message: second });
  supply('queue', { message: first });
  expect(supply('flush')).toHaveLength(2);
  expect((await handle(second)).state).toBe('waiting');
  expect((await handle(first)).state).toBe('executed');
  expect((await handle(second, 2)).state).toBe('executed');
  const facts = () => sql('select count(*) from stock_ledger where warehouse_id=' + f.warehouseId);
  expect(facts()).toBe('0');
  const inbound_order_id = Number(order.inbound_order_id);
  const notice_id = Number(sql('select id from arrival_notice where order_id=' + inbound_order_id));
  await exec('CAP-IN-014', { notice_id, inbound_order_id, version: 2, action: 'revise', dock_id: f.dock.id,
    lines: [{ line_no: 1, qty: '6' }], expected_at: due.toISOString(), reason: '确认卸货',
    window_end: new Date(due.valueOf()+3600000).toISOString() });
  const receipt = await exec('CAP-IN-014', { notice_id, inbound_order_id, version: 3, action: 'arrive',
    receipt_no: 'DEL' + suffix });
  const unit_ref = 'BOX' + suffix;
  const hu = await exec('CAP-WEB-016', { ...scope, code: unit_ref, hu_type: 'pallet', action: 'create' });
  await exec('CAP-IN-008', { receipt_id: receipt.receipt_id, line_no: 1, qty: '4',
    hu_allocations: [{ hu_id: hu.hu_id, qty: '4' }] });
  expect(facts()).toBe('1');
  await handle(second, 3, 'refresh');
  expect(supply('pull').new).toBe(4);
  const result = supply('events').at(-1).event.data.feedback.lines[0];
  expect([result.line_ref, Number(result.expected_qty), Number(result.accepted_qty)]).toEqual(['009', 6, 4]);
  supply('ack');
  const snapshot = { ...envelope, type: 'snapshot', action: 'compare', external_ref: 'Q1', message_id: 'Q1',
    idempotency_key: 'q1', data: { as_of: new Date().toISOString(),
      lines: [{ ...line, quality: 'AVAILABLE', lot: null, bucket: 'warehouse', on_hand: '4' }] } };
  const inventory = await connect(snapshot);
  inventory('queue', { message: snapshot });
  inventory('flush');
  expect((await handle(snapshot)).state).toBe('executed');
  inventory('pull');
  expect(inventory('events')[0].event.data.feedback.state).toBe('matched');
  inventory('ack');
  await exec('CAP-PA-004', { warehouse_id: f.warehouseId });
  const task_ref = sql('select task_no from warehouse_task where warehouse_id=' + f.warehouseId);
  const device = { ...envelope, type: 'device', action: 'observe', external_ref: task_ref, message_id: 'D1',
    idempotency_key: 'd1', data: { task_ref, unit_ref, position: f.dock.code, observation: 'arrived' } };
  const automation = await connect(device);
  automation('queue', { message: device });
  automation('flush');
  const taskState = () => sql('select state from warehouse_task where warehouse_id=' + f.warehouseId);
  const before = taskState();
  expect((await handle(device)).state).toBe('executed');
  automation('pull');
  expect(automation('events')[0].event.data.feedback.state).toBe('observed');
  automation('ack');
  expect(facts()).toBe('1');
  expect(taskState()).toBe(before);
  const disabled = await fetch(new URL('/v1/admin/principals/' + source + '/status', page.url()), {
    method: 'POST', headers: { authorization: 'Bearer ' + auth, 'content-type': 'application/json' },
    body: JSON.stringify({ status: 'disabled' }) });
  expect(disabled.status).toBe(200);
  expect(() => automation('pull')).toThrow(/HTTP 401/);
});

test('同仓双来源按实施关联办理同一生产需求', async ({ page }, info) => {
  test.setTimeout(150_000);
  await login(page);
  const auth = await token(page);
  const suffix = Date.now().toString(36).slice(-6).toUpperCase();
  const f = await buildWarehouse(page, auth, suffix);
  const owner = 'C3OWN' + suffix;
  const manager = 'bind' + suffix;
  const clerk = 'post' + suffix;
  const feeds = [];
  for (const [prefix, roleName] of [['erp', '主报，可办理工单'], ['mes', '参照，禁止执行']]) {
    const source = prefix + suffix;
    const secret = await issue(page, auth, source, f);
    const peer = endpoint(info.outputPath(prefix + '.db'), source, secret, f, 'production');
    const message = { source, target: 'FactoryFlow', schema_version: '1.0', type: 'production',
      external_ref: prefix + '-008', revision: 1, action: 'create', warehouse: f.warehouseCode, owner,
      correlation_id: 'plan-08', idempotency_key: 'K1', message_id: prefix + '-1',
      occurred_at: new Date().toISOString(), data: { required_at: new Date(Date.now()+86400000).toISOString(),
        priority: 'normal', destination: f.rack.code, custody: 'wms',
        lines: [{ material: f.sku, line_ref: '001', unit: 'EA', required_qty: '2' }] } };
    feeds.push({ source, peer, message, roleName });
  }
  for (const code of [manager, clerk]) {
    await role(page, auth, code, code, ['stock.read', 'production.read', 'integration.read',
      ...(code === manager ? ['integration.configure'] : ['integration.process', 'production.write'])]);
    await staff(page, auth, code, code, { warehouses: [f.warehouseId], owners: [f.ownerId] });
  }
  const main = page.locator('.ffwms-page');
  async function center(code: string) {
    await switchUser(page, code);
    await page.goto('/app/integration');
    await selectWarehouse(page, f.warehouseCode);
    await searchPick(page, main.locator('.ant-select-selector').first(), owner);
  }
  await center(manager);
  await main.getByText('配置路由').click();
  for (const { source, peer, message, roleName } of feeds) {
    await main.getByRole('row').filter({ hasText: source }).getByText('设置映射').click();
    await expect(main.getByText(source + ' · ' + f.warehouseCode + ' / ' + owner)).toBeVisible();
    await main.getByText('追加需求关联').click();
    await main.getByLabel('来源单号').fill(message.external_ref);
    await main.getByLabel('统一需求号').fill('0008');
    await main.getByRole('combobox', { name: '来源职责' }).click();
    await page.locator('.ant-select-dropdown:visible').getByText(roleName).click();
    for (const valid of [true, false]) {
      await main.getByLabel(valid ? '正例文件' : '反例文件').setInputFiles({ name: 'sample.json', mimeType: 'application/json',
        buffer: Buffer.from(JSON.stringify(valid ? message : { ...message, revision: 0 })) });
    }
    await main.getByPlaceholder('变更依据').fill('工厂确认的权威矩阵');
    await main.getByText('校验并预览').click();
    await expect(main.getByText(/本次新增需求关联 1/)).toBeVisible();
    await main.getByText('确认发布').click();
    await expect(main.getByText('当前第 1 版')).toBeVisible();
    peer('queue', { message });
    expect(peer('flush')[0].result.state).toBe('received');
  }
  await center(clerk);
  for (const { source, message, peer } of feeds.reverse()) {
    const reference = source.startsWith('mes');
    await main.getByRole('row').filter({ hasText: source }).getByText('查看消息').click();
    await main.getByRole('row').filter({ hasText: message.external_ref }).getByText('核对消息').click();
    await expect(main.getByText(/统一需求号 0008/)).toContainText(reference ? '仅参照' : '主报');
    await expect(main.getByText(/主报来源 erp/)).toContainText('外部单号 erp-008');
    await main.getByPlaceholder('处理或复查依据').fill('生产计划核实');
    await main.getByText('执行本版').click();
    await expect(main.getByText('待投递', { exact: true })).toBeVisible();
    if (reference) await expect(main.getByText(/仅参照来源，已拒绝执行/)).toBeVisible();
    else await expect(main.getByText(/主报来源 erp/)).toContainText('最新生效第 1 版 · 工单 INT-');
    expect(sql('select count(*) from production_order where warehouse_id=' + f.warehouseId)).toBe(reference ? '0' : '1');
    expect(peer('pull').new).toBe(1);
    expect(peer('events')[0].event.data.state).toBe(reference ? 'rejected' : 'executed');
    await page.screenshot({ path: evidence + (reference ? '/reference.png' : '/authority.png'), fullPage: true });
  }
});
