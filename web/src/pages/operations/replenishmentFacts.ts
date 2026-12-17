const reasons: Record<string, string> = {
  rule_disabled: '策略已停用', above_min_level: '尚未达到补货触发条件',
  already_covered_by_open_tasks: '在手与未完成任务已覆盖目标量',
  no_free_source_stock: '来源没有可用于补货的库存，请核对批次、质量、预占和安全库存。',
  target_location_full: '目标库位剩余容量不足', no_legal_quantity: '可移数量不足一个补货批量',
};
export function planMessage(plan: { suggested_qty: string; reasons: string[]; source_code: string }, unit: string) {
  if (Number(plan.suggested_qty) > 0) return '建议从 ' + plan.source_code + ' 补入 ' + plan.suggested_qty + ' ' + unit;
  return plan.reasons.map(reason => reasons[reason] ?? '请复核补货条件').join('。') || '暂无补货需求';
}
