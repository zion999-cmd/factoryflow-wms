export type Topic = {
  value: string; label: string; path: string; unit: string; threshold: string; permissions: string[];
};

export const topics: Topic[] = [
  ['short', '安全库存不足', '/inventory', '基本单位', '1', 'stock.read'],
  ['surplus', '库存超过上限', '/inventory', '基本单位', '100', 'stock.read'],
  ['expiry', '临期与过期', '/inventory', '天', '30', 'stock.read'],
  ['quarantine', '待检积压', '/inbound/inspection', '小时', '24', 'stock.read'],
  ['idle', '长期占位', '/inventory', '天', '90', 'stock.read'],
  ['capacity', '可见库容紧张', '/reports', '%', '90', 'designer.read'],
  ['held', '持续占用未发', '/outbound', '小时', '72', 'outbound.read'],
  ['late', '超过发运承诺', '/outbound', '小时', '0', 'outbound.read'],
  ['readiness', '订单齐套不足或争用', '/outbound', '固定', '0', 'outbound.read', 'production.read', 'stock.read'],
  ['unallocated', '出库未足额分配', '/outbound', '固定', '0', 'outbound.read'],
  ['delay', '预计到货延迟', '/inbound', '小时', '0', 'inbound.read'],
  ['production', '生产缺料', '/production', '固定', '0', 'production.read', 'stock.read', 'inbound.read', 'outbound.read'],
  ['tasks', '任务超时', '/tasks', '小时', '24', 'task.read'],
  ['accuracy', '盘点差异', '/counting', '固定', '0', 'count.read'],
  ['exchange_production', '生产消息异常', '/integration?kind=production', '小时', '1', 'integration.read', 'production.read'],
  ['exchange_supply', '供应消息异常', '/integration?kind=supply', '小时', '1', 'integration.read', 'inbound.read'],
  ['exchange_snapshot', '库存对账异常', '/integration?kind=snapshot', '小时', '1', 'integration.read', 'stock.read'],
  ['exchange_device', '设备消息异常', '/integration?kind=device', '小时', '1', 'integration.read', 'task.read'],
  ['loss', '异常待处置', '/incidents', '小时', '24', 'stock.read', 'incident.read'],
].map(([value, label, path, unit, threshold, ...permissions]) =>
  ({ value: value!, label: label!, path: path!, unit: unit!, threshold: threshold!, permissions }));

export const desks = [
  ['生产主管', 'production', 'short', 'delay', 'tasks'],
  ['仓库主管', 'late', 'held', 'readiness', 'unallocated', 'delay', 'capacity', 'tasks', 'loss'],
  ['库存管理员', 'short', 'surplus', 'accuracy', 'expiry', 'idle', 'held'],
  ['班组长', 'tasks', 'delay', 'late'],
  ['质量人员', 'quarantine', 'expiry', 'loss'],
  ['企业管理者', 'production', 'readiness', 'unallocated', 'late', 'capacity', 'idle', 'tasks', 'loss'],
  ['实施及系统管理员', 'exchange_production', 'exchange_supply', 'exchange_snapshot', 'exchange_device'],
].map(([label, ...kinds]) => ({ label: label!, kinds }));

export function allowedDesks(canAll: (permissions: string[]) => boolean) {
  const visible = topics.filter(t => canAll(t.permissions));
  return desks.map(d => ({ label: d.label, value: d.label, entries: visible.filter(t => d.kinds.includes(t.value)) }))
    .filter(d => d.entries.length || (d.label === '实施及系统管理员' && canAll(['admin.identity'])));
}

export type Area = { warehouse_id: number; owner_id: number };
export type Key = Area & { kind: string; product_id?: number };
export type Hit = { order_no?: string; peer?: string; message_id?: string; source: string; reference: string; basis: string; sku?: string; person?: string; since?: string };
export type Case = Hit & { id: number; state: 'open' | 'handled' | 'resolved'; assignee: string; mine: boolean;
  version: number; detected_at: string; checked_at: string; resolved_at?: string; kind?: string; severity?: string;
  product_id?: number };
export type Rule = { version: number; enabled: boolean; threshold: string; recipient: number; recipient_code: string;
  severity: string };
export type Rows<T> = { total: number; rows: T[] };
export type Inbox = Rows<Case> & { sku?: string; owner_code: string; rule: Rule | null };
export const actions: Record<string, string> = { detect: '发现', changed: '来源变化', assign: '重新分派',
  handle: '登记处理', verify: '复查解除' };
export const status = { open: '待处理', handled: '待复查', resolved: '已解除' };
export const read = 'CAP-ALR-001';
