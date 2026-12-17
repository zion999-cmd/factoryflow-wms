export function localDateTime(value?: string | null) {
  if (!value) return '';
  const instant = new Date(value);
  return new Date(instant.getTime() - instant.getTimezoneOffset() * 60_000).toISOString().slice(0, 16);
}

export function scheduledTime(value: unknown) {
  const parsed = new Date(String(value));
  if (!Number.isFinite(parsed.getTime()) || localDateTime(parsed.toISOString()) !== value) {
    throw new Error('请核对当地日期和时间。');
  }
  return parsed.toISOString();
}

export function noticePlan(values: Record<string, unknown>, lines: { line_no: number }[]) {
  if (Boolean(values.dock_id) !== Boolean(values.window_end)) {
    throw new Error('请同时填写预约月台与结束时间，或同时留空。');
  }
  const items = lines.map(({ line_no }) => ({
    line_no, qty: String(values['qty_' + line_no] ?? '0'),
  })).filter(item => {
    if (!Number.isFinite(Number(item.qty)) || Number(item.qty) < 0) {
      throw new Error('请核对第 ' + item.line_no + ' 行的到货数量，不能为负数。');
    }
    return Number(item.qty) > 0;
  });
  if (!items.length) throw new Error('至少安排一行正数到货数量。');
  return {
    lines: items, expected_at: scheduledTime(values.expected_at),
    ...(values.dock_id ? { dock_id: values.dock_id, window_end: scheduledTime(values.window_end) } : {}),
  };
}
