const controls = { sku: '物料', uom: '单位', qty: '实存', held: '冻结', reserved: '预占' };
const detail = { line: '来源行', location: '库位', ...controls, lot: '批次', expiry: '有效期',
  serial: '序列号', hu: '容器', quality: '质量', quality_ref: '质量凭证', reason: '冻结原因',
  responsible: '责任人', freeze_ref: '冻结凭证', order_no: '销售出库单', order_line: '出库行' };
export const formats = { rows: detail, controls };
export type FileKind = keyof typeof formats;
export type Row = Record<string, string>;
export const quality: Row = { AVAILABLE: '可用', BLOCKED: '封锁', QUARANTINE: '隔离' };

export function template(kind: FileKind) {
  return Object.values(formats[kind]).join('\t');
}

export function parseFile(kind: FileKind, text: string): Row[] {
  const lines = text.replace(/^\uFEFF/, '').replace(/\r\n/g, '\n').replace(/\n$/, '').split('\n');
  if (lines.shift() !== template(kind)) throw new Error('表头不匹配，请使用对应的 UTF-8 制表符模板。');
  if (lines.length < 1 || lines.length > 2000) throw new Error('每份应有 1 至 2000 行。超限请停止切换，不能截断或分批建账。');
  const keys = Object.keys(formats[kind]);
  return lines.map((line, i) => {
    const cells = line.split('\t');
    if (cells.length !== keys.length) throw new Error('文件第 ' + (i + 2) + ' 行列数不符，请保留空列。');
    const row: Row = Object.fromEntries(keys.map((k, j) => [k, cells[j]!]));
    if (kind === 'rows') {
      const match = Object.entries(quality).find(([code, label]) => row.quality === label || row.quality === code);
      if (!match) throw new Error('文件第 ' + (i + 2) + ' 行质量须为可用、封锁或隔离。');
      row.quality = match[0];
    }
    return row;
  });
}
