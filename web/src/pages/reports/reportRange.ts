import type { ReportEnvelope, ReportKind } from '../../api/console';

type Row = Record<string, unknown>;

export function reportKey(kind: ReportKind, row: Row) {
  if (kind === 'documents') return [row.kind, row.document_id].join('/');
  if (kind === 'balance') return [row.location_id, row.identity_id].join('/');
  return String(row.id);
}

export async function reportRange(kind: ReportKind, total: number,
  read: (offset: number, limit: number) => Promise<ReportEnvelope>) {
  const result: Row[] = [];
  const seen = new Set<string>();
  while (result.length < total) {
    const page = await read(result.length, 200);
    const rows = page.rows;
    if (page.kind !== kind || page.total !== total || page.offset !== result.length ||
        !rows?.length || result.length + rows.length > total) {
      throw new Error('范围变化或结果不完整，请刷新报表后重新导出。');
    }
    for (const row of rows) {
      const key = reportKey(kind, row);
      if (seen.has(key)) throw new Error('报表行发生重复，请刷新后重新导出。');
      seen.add(key);
      result.push(row);
    }
  }
  return result;
}
