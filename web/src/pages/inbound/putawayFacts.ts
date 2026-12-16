import type { DocumentLine } from '../../api/console';

export function qualityName(value?: string | null) {
  switch (value) {
    case 'AVAILABLE': return '可用';
    case 'QUARANTINE': return '待检';
    case 'BLOCKED': return '隔离';
    case 'DAMAGED': return '破损';
    case 'REJECTED': return '不合格';
    default: return '未知';
  }
}

export function pendingLines(lines: DocumentLine[]) {
  return lines.filter(line => ['pending', 'in_progress'].includes(line.state) && !Number(line.confirmed_qty));
}

export function executionFacts(qty: unknown, evidence: unknown) {
  const value = String(evidence ?? '').trim();
  return { qty: String(qty), evidence: value ? [{ kind: 'manual', value }] : undefined };
}
