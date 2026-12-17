const reasons: Record<string, string> = {
  lot_expired: '批次已过期', lot_blocked: '批次锁定', lot_inactive: '批次已停用',
  lot_future: '尚未到生产日', lot_unknown: '缺少有效期', lot_short: '剩余效期不足',
  zone_gate: '此库位不可分配', quality_gate: '质量状态限制', scope_hold: '范围冻结',
  no_balance: '暂无库存',
};

export function allocationReason(value: string) {
  return reasons[value] ?? '请核对库存限制';
}

export function lifeText(days: number | null) {
  if (days === null) return '效期未知';
  if (days === 0) return '今日到期';
  return days < 0 ? '已过期 ' + -days + ' 天' : '剩余 ' + days + ' 天';
}
