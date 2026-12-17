export const methods = [
  { value: 'percent', label: '比例抽检' },
  { value: 'fixed', label: '定量抽检' },
  { value: 'full', label: '全检' },
];

export function inspectionBody(values: Record<string, unknown>) {
  const { qty, method, sampled, defective, reason, report, decision } = values;
  return {
    qty: String(qty), approve: decision === 'pass', reason,
    inspection: { method, ...(method === 'full' ? {} : { value: values[String(method)] }),
      sampled, defective, report },
  };
}

export function inspectionText(fact?: Record<string, string> | null) {
  if (!fact) return '未登记抽样';
  const method = methods.find(m => m.value === fact.method)?.label ?? '未知方式';
  const rate = fact.method === 'percent' ? ` ${fact.value}%` : '';
  return `${method}${rate} · 应检 ${fact.planned} · 实检 ${fact.sampled} · 不合格 ${fact.defective} · ${fact.report}`;
}
