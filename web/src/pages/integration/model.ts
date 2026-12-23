import type { Area } from '../dashboard/riskCatalog';

export const read = 'CAP-IGW-002';
export const types = [
  { value: 'production', label: '生产需求', read: 'production.read', write: 'production.write', path: '/production' },
  { value: 'supply', label: '供应计划', read: 'inbound.read', write: 'inbound.receive', path: '/inbound' },
  { value: 'snapshot', label: '库存快照', read: 'stock.read', write: '', path: '/inventory' },
  { value: 'device', label: '设备观察', read: 'task.read', write: '', path: '/tasks' },
];
export type Topic = typeof types[number];
export type Filter = Area & { kind: string };
export type Context = Filter & { peer: string };
export type Data = Record<string, unknown>;
export type Commit = (cap: string, fields: Data) => Promise<void>;
export type Message = { message_id: string; revision: number; state: string; external_ref: string;
  action: string; attempts: number; version: number; reason?: string; mapping_version: number; outstanding: number;
  received_at: string };
export type Content = Data & { lines?: Data[] };
export type Envelope = { external_ref: string; action: string; data: Content; revision: number; message_id: string };
export type Event = {
  payload: { message_id: string; occurred_at: string; data: { state: string; feedback?: Content } };
  comparison?: string; attempts: number; delivered?: string; confirmed?: string;
  checks: { state: string; actor: string; at: string; note?: string; observed?: Content;
    changes?: { line_ref?: string; field: string }[] }[];
};
export type Detail = Message & {
  authority?: { source: string; external_ref: string; number: string | null; revision: number | null };
  demand?: { demand_id: string; role: 'authority' | 'reference'; mapping_version: number };
  envelope: Envelope; events: Event[] };
export const phases: Record<string, string> = {
  received: '待执行', executed: '已执行', waiting: '等待前序版本', failed: '执行失败',
  rejected: '已拒绝', disputed: '库存待核实', resolved: '已核清',
};
export const labels: Record<string, string> = {
  new_links: '本次新增需求关联', unidentified: '登记前待核实在办工单', production_routes: '生产来源（含停用）',
  unconfirmed: '待签收反馈', unresolved: '待核清反馈',
  ...phases, create: '创建', cancel: '取消', revise: '修订', release: '下达', observe: '记录观察', compare: '核对库存',
  unknown: '数据不足', different: '结果不一致', difference: '库存差异', matched: '一致', review: '更正待复查',
  verified: '已复查', observed: '仅登记', draft: '草稿', cancelled: '已取消', released: '已下达',
  closed: '已关闭', expected: '待预约', scheduled: '已预约', arrived: '已到达', accepted: '已接受', fault: '设备异常',
  AVAILABLE: '合格', QUARANTINE: '隔离', BLOCKED: '禁用', SCRAPPED: '报废', transit: '在途', warehouse: '仓内',
  normal: '普通', urgent: '紧急', wms: '仓库管理', mes: '制造接管', receiving: '收货中', completed: '已完成',
  partially_received: '部分实收', inspected: '已检验', putaway: '上架中', partially_accepted: '部分接收',
};
export const fields: Record<string, string> = {
  schema_version: '协议版本', source: '来源', target: '目标', warehouse: '仓库', owner: '货主',
  message_id: '消息号', idempotency_key: '防重复标识', occurred_at: '发生时间', correlation_id: '关联号',
  causation_id: '原消息', type: '类型', action: '动作', external_ref: '外部单号', revision: '外部版本', data: '业务内容',
  lines: '明细', lot: '批次', material: '物料', unit: '单位', line_ref: '外部行', quality: '质量', bucket: '范围',
  number: '业务单号', state: '状态', business_version: '业务版本', custody: '责任模式', priority: '优先级',
  reason: '原因', expected_at: '预计到达', required_at: '需求时间', as_of: '对账时间', destination: '供料点',
  task_ref: '任务', unit_ref: '容器', position: '位置', observation: '观察', receipt: '收货单', receipt_state: '收货状态',
  required_qty: '需求', issued_qty: '已出账', consumed_qty: '已消耗', returned_qty: '已退',
  expected_qty: '预计', arrived_qty: '到场', accepted_qty: '实收', inbound_ref: '入库单', inbound_line: '入库行',
  on_hand: '在手', declared_qty: '申报', actual_qty: '账面', correction: '更正消息',
};
export function valueOf(field: string, value: unknown) {
  if (value == null) return '—';
  const str = String(value);
  if (field.endsWith('_at') || field === 'as_of') return new Date(str).toLocaleString();
  if (['state', 'quality', 'observation', 'bucket', 'custody', 'priority', 'receipt_state'].includes(field))
    return labels[str] ?? '待核实';
  return str;
}

export function allowed(row: Message, kind: string) {
  if (['received', 'waiting', 'failed'].includes(row.state)) return ['process', 'reject'];
  if (row.state === 'disputed') return ['resolve'];
  if (row.state === 'executed' && ['production', 'supply'].includes(kind)) return ['refresh'];
  return [];
}
