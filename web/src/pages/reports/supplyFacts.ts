import { quantities, type Material } from '../production/facts';

export type Projection = {
  kind: 'production' | 'customer';
  as_of: string; required_at: string;
  estimated_material_at: string | null; materials_ready: boolean | null;
  rows: Line[];
};
type Entry = Record<string, string | null>;
export type Line = {
  sku: string; uom: string; qty: string; available: string; remaining: string; gap: string;
  physical: string; reserved: string; transit: string; expires_before_need: string;
  sales: string; production: string; prior_gap: string; at_risk_if_prioritised: string;
  scheduled: string; expected: string; delayed: string; later_or_unknown: string;
  protected_gap: string; safety: string | null; safety_at: string | null; shortage_at: string | null;
  sufficient_at: string | null; lead_days: string | null; deviation_hours: string | null;
  notices: number; receipts: number; consumed: string | null; coverage_days: string | null;
  consumption_events: number; sources: Entry[]; curve: Entry[];
};

export function demands(lines: Material[]) {
  if (!lines.length) return [];
  return quantities(lines).map((item, i) => {
    const safety = lines[i]?.safety?.trim();
    if (safety && !/^[0-9]{1,16}([.][0-9]{1,4})?$/.test(safety)) throw new Error('请核对情景安全线。');
    return safety ? { ...item, safety } : item;
  });
}

export const kinds = new Map(Object.entries({
  sales: '销售需求', production: '生产需求', scheduled: '已预约', expected: '到货预告', delayed: '逾期未到',
  unknown: '待核实供应时间', transfer_out: '跨仓调出', transfer_in: '跨仓调入',
}));

export function readiness(value: boolean | null) {
  return value == null ? '未提供展开用料，齐套未知' : value ? '现有物料齐套' : '现有物料有缺口';
}
