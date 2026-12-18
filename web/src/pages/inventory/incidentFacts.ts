export const categories: Record<string, string> = {
  damage: '损毁', contamination: '污染', deterioration: '变质', expiry: '过期',
  packaging: '包装或载具受损', loss: '疑似损耗', quality: '质量异常',
};
export const stages: Record<string, string> = {
  receiving: '收货', storage: '保管', picking: '拣货', transfer: '搬运或调拨',
  production: '生产交接', return: '退回', counting: '清点',
};
export const states: Record<string, string> = {
  open: '待调查', investigated: '待判定', restore: '待确认恢复', scrap: '待审批核销',
  recovered: '已恢复待结案', posted: '已核销待实物处置', disposed: '已处置待结案', closed: '已结案',
};
export const actions: Record<string, string> = {
  report: '登记异常', take: '接手处理', investigate: '记录调查结论', reject: '退回重查',
  restore: '判定恢复', scrap: '判定报废', recover: '确认恢复', post: '报废核销',
  dispose: '确认实物处置', close: '核实结案',
};
export const options = (names: Record<string, string>) =>
  Object.entries(names).map(([value, label]) => ({ value, label }));

export interface Incident {
  id: number; version: number; reference: string; state: string; owner: string; warehouse: string;
  category: string; stage: string; sku: string; location: string; qty: string; uom: string;
  reporter: string; responsible: string; created_at: string;
}
export type Event = { action: string; actor: string; note: string; evidence: string;
  version: number; at: string; document?: string };
export interface Detail extends Incident {
  allowed: string[]; history: Event[]; quality: string; serial?: string; lot?: string; hu?: string;
  scrap: Record<string, unknown> | null; resume_id?: string; document?: string;
}

export const decisions = new Set(['reject', 'restore', 'scrap']);
export const work = ['incident.read', 'incident.write', 'stock.read', 'count.write'];

export function visibleActions(row: Pick<Detail, 'state' | 'allowed' | 'responsible' | 'reporter' | 'history'>,
  actor: string, handle: boolean, decide: boolean) {
  if (row.state === 'closed') return [];
  const mine = row.responsible === actor;
  const independent = !mine && actor !== row.reporter &&
    !row.history.some(e => e.action === 'investigate' && e.actor === actor);
  const result = row.allowed.filter(a => decisions.has(a) ? decide && independent : mine && handle);
  if (handle && !mine && row.state !== 'restore' && row.state !== 'scrap') result.push('take');
  return result;
}
