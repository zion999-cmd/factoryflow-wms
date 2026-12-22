export type Material = { safety?: string; product_id?: number; sku?: string; qty: string; uom?: string };
export type Production = {
  stopped?: boolean; id: number; version: number; order_no: string; warehouse_id: number; owner_id: number; owner: string;
  required_at: string; priority: string; custody: string; location_id: number; location: string;
  state: string; responsible: string; lines: Material[]; note?: string | null;
};

export const states = new Map(Object.entries({
  draft: '草稿', released: '已下达', cancelled: '已取消', closed: '已关闭',
}));

export function quantities(lines: Material[]) {
  if (!lines?.length || lines.some(line => !line.product_id || !line.uom || !line.qty.trim())) {
    throw new Error('请逐行填写物料和基本单位数量。');
  }
  return lines.map(({ product_id, uom, qty }) => ({ product_id, uom, qty: qty.trim() }));
}

export function localTime(value: string) {
  const time = new Date(value);
  return new Date(time.getTime() - time.getTimezoneOffset() * 60000).toISOString().slice(0, 19);
}

export function scopeKey(row: Production) {
  return { order_id: row.id, version: row.version };
}

export function feedActions(state: string, custody: string, stopped = false) {
  if (stopped && state === 'prepare') return ['withdraw'];
  if (stopped && state === 'deliver') return ['return'];
  if (state === 'prepare') return ['deliver', 'withdraw'];
  if (state === 'deliver') return ['handover', 'return'];
  if (state === 'handover') return custody === 'wms' ? ['consume', 'return'] : ['consume'];
  return [];
}
