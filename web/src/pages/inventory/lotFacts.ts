export function traceViews(receiving: boolean, outbound: boolean, production = false) {
  return [
    { key: 'positions', label: '当前在库' },
    ...(receiving ? [{ key: 'receipts', label: '收货来源' }] : []),
    ...(outbound ? [{ key: 'reserved', label: '出库占用' }, { key: 'shipped', label: '实际发运' }] : []),
    ...(production ? [{ key: 'production', label: '生产占用' }, { key: 'usage', label: '生产实作' }] : []),
    { key: 'movements', label: '库存流转' },
  ];
}

const movements = new Map(Object.entries({
  production_supply: '生产送达', production_return: '余料回库',
  production_consume: '生产消耗', production_handover: '制造接管',
  receipt: '收货', receipt_over_accepted: '接收超收差异', putaway: '上架', return_receipt: '退货收货',
  quality: '质量转换', quality_release: '待检判定', shipment: '发运', pick: '拣货', pick_reverse: '退拣',
  transfer: '移库', transfer_out: '调拨发出', transfer_in: '调拨到达', transfer_compensate: '调拨补偿',
  count_adjustment: '盘点调整', loss_recovery: '损失找回', loss_write_off: '损失核销',
}));

export function movementName(code?: string) {
  return movements.get(code ?? '') ?? '其他库存事务';
}
