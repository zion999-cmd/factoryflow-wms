export type View = 'sku' | 'position' | 'flow' | 'consume' | 'health';
export type Fact = { product_id: number; sku: string; known?: boolean } & Record<string, unknown>;
export type Result = { view: View; total: number; rows: Fact[]; since: string; until: string; snapshot: string };

const labels: Record<string, string> = {
  zone: '库区', on_hand: '在手', held: '冻结', reserved: '预占', expires: '到期日', remaining: '剩余天数',
  lot_blocked: '批次锁定', quality: '质量', transit: '在途', carrier: '载具', carrier_status: '载具状态', parent_hu: '上层容器',
  sku: '物料', name: '名称', uom: '单位', opening: '期初', initial: '期内建账', incoming: '流入', outgoing: '流出', closing: '期末',
  category: '物料分类', activity_class: '流出量 ABC', activity_state: '活动情况',
  turns: '期间周转次数', age_new: '不足 30 天', age_middle: '30 至不足 90 天', age_old: '90 天及以上',
  location: '库位', lot: '批次', serial: '序列号', hu: '装载单元', known: '存量核对',
  at: '过账时间（UTC）', qty: '变动', movement_type: '业务类型', task_ref: '任务凭据', command_ref: '过账凭据',
  period: '期间起日（UTC）', consumed: '实际消耗', wms: '仓管线边消耗', mes: '制造回传消耗', events: '消耗笔数',
};
export const movement: Record<string, string> = {
  opening: '期初建账', kit_assemble: '组套', kit_disassemble: '拆套', kit_reverse: '组套撤销', receipt: '收货', putaway: '上架', transfer: '移库或调拨到货', transfer_out: '调出', transfer_in: '调回',
  transfer_compensate: '调拨补偿', receipt_over_accepted: '接收超量', pick: '拣货', pick_reverse: '退拣',
  quality: '质量转换', quality_release: '质量放行', loss_recovery: '损失恢复', loss_write_off: '损失核销',
  move: '移位', shipment: '发运', count_adjustment: '盘点调整', production_consume: '线边消耗',
  production_handover: '制造接管', production_return: '生产退料', production_deliver: '生产送料',
  return_receipt: '退货收货', supplier_return: '退供', scrap: '报废', repack: '换装',
};
const quantity = ['opening', 'initial', 'incoming', 'outgoing', 'closing'];
const identity = ['location', 'lot', 'serial', 'hu'];
const views: Record<View, string[]> = {
  sku: [...quantity, 'turns', 'age_new', 'age_middle', 'age_old', 'known', 'category', 'activity_class', 'activity_state'],
  health: ['category', 'zone', ...identity, 'parent_hu', 'carrier', 'carrier_status', 'on_hand', 'held',
    'reserved', 'quality', 'transit', 'lot_blocked', 'expires', 'remaining'],
  position: [...identity, ...quantity, 'known'],
  flow: ['at', 'movement_type', 'qty', ...identity, 'task_ref', 'command_ref'],
  consume: ['period', 'consumed', 'wms', 'mes', 'events'],
};

export function headings(view: View) {
  return ['sku', 'name', 'uom', ...views[view]].map(key => ({ key, title: labels[key] ?? key }));
}

export function renderFact(row: Fact, key: string) {
  const raw = row[key];
  if (key === 'carrier_status' || key === 'quality') {
    const states: Record<string, string> = { available: '空闲', occupied: '占用', departed: '已离仓', retired: '已退役',
      AVAILABLE: '可用', QUARANTINE: '待检', BLOCKED: '冻结', SCRAPPED: '报废' };
    return states[String(raw)] ?? '—';
  }
  if (key === 'remaining' && raw == null) return '未知';
  if (key === 'hu' && raw == null && 'loose' in row) return row.loose ? '散件' : '待核实';
  if (key === 'lot_blocked' || key === 'transit') return raw == null ? '—' : raw ? '是' : '否';
  if (key === 'activity_class') return raw == null ? '无可比依据' : String(raw);
  if (key === 'activity_state') return raw === 'inactive' ? '核查呆滞' : raw === 'moving' ? '有流出' : '—';
  if (key === 'known') return raw ? '已对平' : '依据不足';
  if (key === 'movement_type') return movement[String(raw)] ?? '其他过账';
  if (raw == null) return [...quantity, 'turns', 'age_new', 'age_middle', 'age_old'].includes(key) ? '未知' : '—';
  return String(raw);
}

export function csvCell(value: string): string {
  const literal = /^[\s\uFEFF]*[=+@-]/.test(value) && !/^-\d+(\.\d+)?$/.test(value) ? "'" + value : value;
  return '"' + literal.replace(/"/g, '""') + '"';
}

export async function fullRange(initial: Result, read: (offset: number) => Promise<Result>) {
  const rows: Fact[] = [];
  while (rows.length < initial.total) {
    const page = await read(rows.length);
    if (!page.rows.length || page.total !== initial.total || page.until !== initial.until ||
        page.since !== initial.since || page.view !== initial.view || page.snapshot !== initial.snapshot ||
        rows.length + page.rows.length > initial.total) {
      throw new Error('查询结果已变化，未生成不完整文件。请重新查询。');
    }
    rows.push(...page.rows);
  }
  return rows;
}
