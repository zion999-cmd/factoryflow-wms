import type { PutbackLine } from '../../api/console';

export function confirmations(line: Pick<PutbackLine, 'hu_code' | 'serial_no'>) {
  const fields = [['to_code', '原货位'], ['qty', '退回实数']];
  if (line.hu_code) fields.push(['hu_code', '载具编码']);
  if (line.serial_no) fields.push(['serial_no', '序列号']);
  return fields as [string, string][];
}
