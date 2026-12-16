import type { DocumentLine } from '../../api/console';

export const shortReasons: Record<string, string> = {
  missing: '现场短少', damage: '发现损坏', quality: '质量异常', inaccessible: '无法取货',
  other: '其他', unknown: '原因未知',
};

export const pendingPicks = (lines: DocumentLine[]) =>
  lines.filter(line => ['pending', 'in_progress'].includes(line.state));
