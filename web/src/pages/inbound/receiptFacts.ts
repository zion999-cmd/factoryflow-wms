/** 逐行使用原单剩余，避免大数精度损失或为超收预填整单需求。 */
export function suggestedReceipt(value?: string) {
  if (!value || !/^\d+(\.\d+)?$/.test(value) || !/[1-9]/.test(value)) return '';
  return value.replace(/(\.\d*?)0+$/, '$1').replace(/\.$/, '');
}

export function scannedSerials(value: unknown) {
  if (!value) return undefined;
  return String(value).split(/\r?\n/).map(s => s.trim()).filter(Boolean);
}
