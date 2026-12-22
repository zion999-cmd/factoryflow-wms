import { phases } from '../integration/model';
import { categories, stages, states } from '../inventory/incidentFacts';
import { kindLabel, stateLabel } from '../../components/StatusTag';
import { csvCell } from './historyFacts';

export const books = [
  ['inbound', '入库达成', '005', 'inbound.read'],
  ['receipt', '收货实绩', '005', 'inbound.read'],
  ['outbound', '出库履约', '006', 'outbound.read'],
  ['tasks', '任务与人员效率', '007', 'task.read'],
  ['accuracy', '盘点准确率', '008', 'count.read'],
  ['loss', '异常与损耗', '009', 'incident.read', 'stock.read'],
  ['quality', '质量转换', '010', 'stock.read'],
  ['customer', '客户退回', '011', 'return.read'],
  ['supplier', '供应商退回', '011', 'return.read'],
  ['production', '工单供料', '012', 'production.read'],
  ['returns', '制造退料与完工', '013', 'production.read', 'inbound.read'],
  ['exchange_production', '生产交换', '016', 'integration.read', 'production.read'],
  ['exchange_supply', '供应交换', '017', 'integration.read', 'inbound.read'],
  ['exchange_snapshot', '库存对账', '018', 'integration.read', 'stock.read'],
  ['exchange_device', '设备反馈', '019', 'integration.read', 'task.read'],
  ['carrier', '载具流转', '020', 'stock.read'],
  ['carrier_pool', '货主空载具记录', '021', 'carrier.write'],
  ['review', '单据审批时效', '014', 'approval.read'],
].map(([value, label, code, ...permissions]) => ({ value: value!, label: label!, cid: 'CAP-RPT-' + code, permissions }));

export type RecordRow = Record<string, string | null>;
export type Result = {
  info: { title: string; source: string; date: string; path: string; formula: string; version: number };
  dimensions: string[]; rows: RecordRow[]; columns: Record<string, string>; total: number;
  snapshot: string; since: string; until: string; view: string; workbook?: string | null;
};

const terms: Record<string, string> = {
  normal: '普通', urgent: '紧急', supplier: '供应商', production: '生产', transfer: '调拨', return: '退货',
  customer_return: '客户退货', supplier_return: '供应商退货', gain: '盘盈', loss: '盘亏', equal: '相符',
  wms: '仓管线边', mes: '制造接管', finished: '完工', unused: '余料', defect: '不良退料', damage: '损坏',
  storage: '存储', inbound: '入库', outbound: '出库', location: '库位', blind: '盲盘', visible: '明盘',
  investigated: '已调查', repacked: '已换装', recovered: '已恢复', disposed: '已处置', executed: '已执行',
  invalidated: '已失效', withdrawn: '已撤回', spoilage: '变质', receiving: '收货', shipping: '发运',
};
const carrierTerms: Record<string, string> = {
  opening: '期初观测', register: '登记', bind: '绑定', unbind: '解绑', move: '位置变化',
  depart: '随货离仓', retire: '报废', recover: '回收', change: '状态变化',
  departed: '已离仓', retired: '已报废', available: '空闲', occupied: '已绑定',
};
export function display(field: string, value: string | null | undefined, topic?: string) {
  if (value == null) return '—';
  if (field === 'at') return new Date(value).toLocaleString();
  if (field === 'period') return value.slice(0, 10);
  if (topic === 'carrier' || topic === 'carrier_pool') {
    return field === 'category' || field === 'state' ? carrierTerms[value] ?? '待核实' : value;
  }
  if (topic?.startsWith('exchange_')) {
    if (field === 'state') return phases[value] ?? '待核实';
    return value;
  }
  if (topic === 'loss') {
    if (field === 'state') return states[value] ?? '待核对';
    if (field === 'stage') return stages[value] ?? '待核对';
    if (field === 'category') return categories[value] ?? '其他异常';
  }
  if (field === 'state') {
    if (value === 'open') return '进行中';
    if (value === 'released') return '已下达';
    if (value === 'receiving') return '收货中';
    return terms[value] ?? stateLabel(value);
  }
  if (field === 'category' || field === 'stage') return terms[value] ?? kindLabel(value);
  return value;
}

export async function complete(first: Result, next: (offset: number) => Promise<Result>) {
  const rows: RecordRow[] = [];
  while (rows.length < first.total) {
    const result = await next(rows.length);
    if (!result.rows.length || result.snapshot !== first.snapshot || result.total !== first.total ||
        result.view !== first.view || result.until !== first.until || result.since !== first.since ||
        rows.length + result.rows.length > first.total) throw new Error('范围变化，请重新查询。');
    rows.push(...result.rows);
  }
  return rows;
}

export function matrix(result: Result, rows: RecordRow[]) {
  const keys = Object.keys(result.columns);
  return [Object.values(result.columns), ...rows.map(row => keys.map(key => display(key, row[key], result.view)))];
}

export function csv(data: string[][]) {
  return '\uFEFF' + data.map(row => row.map(csvCell).join(',')).join('\r\n');
}

export function printReport(result: Result, data: string[][]) {
  const popup = window.open('', '_blank');
  if (!popup) throw new Error('请允许本页面打开打印窗口。');
  popup.opener = null;
  const doc = popup.document;
  doc.title = result.info.title;
  const css = doc.createElement('style');
  css.textContent = '@page{size:landscape}body{font:12px sans-serif}table{border-collapse:collapse;width:100%}td,th{border:1px solid #aaa;padding:4px}tr{break-inside:avoid}';
  doc.head.append(css);
  const caption = doc.createElement('h2');
  caption.textContent = doc.title;
  doc.body.append(caption, result.info.source + ' · ' + result.since + ' 至 ' + result.until + ' · ' + result.info.formula);
  const table = doc.createElement('table');
  const head = table.createTHead();
  const body = table.createTBody();
  data.forEach((values, index) => {
    const tr = (index ? body : head).insertRow();
    for (const value of values) tr.insertCell().textContent = value;
  });
  doc.body.append(table);
  popup.print();
}
