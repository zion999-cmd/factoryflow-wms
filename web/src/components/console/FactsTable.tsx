/**
 * Render a capability's result as labelled facts (P0006.3 §12).
 *
 * A JSON blob is not a product screen: an operator cannot read a nesting of objects and keys, and
 * it hides which numbers matter. This renders the flat facts the server returned, keeps nested
 * structures as a bounded summary, and never invents a field.
 */
import { Table, Typography } from 'antd';

function describe(value: unknown): string {
  if (value === null || value === undefined) return '—';
  if (typeof value === 'number' || typeof value === 'boolean') return String(value);
  if (typeof value === 'string') return value;
  if (Array.isArray(value)) {
    return value.length === 0 ? '无' : `${value.length} 项`;
  }
  const keys = Object.keys(value as Record<string, unknown>);
  return keys.length === 0 ? '无' : `${keys.length} 个字段`;
}

export function FactsTable({ data, title }: { data: Record<string, unknown>; title?: string }) {
  const rows = Object.entries(data).map(([key, value]) => ({ key, value }));
  return (
    <>
      {title && (
        <Typography.Text type="secondary" style={{ fontSize: 12 }}>{title}</Typography.Text>
      )}
      <Table
        size="small"
        rowKey="key"
        pagination={false}
        dataSource={rows}
        columns={[
          { title: '字段', dataIndex: 'key', width: 220 },
          { title: '值', dataIndex: 'value', render: (value: unknown) => describe(value) },
        ]}
      />
    </>
  );
}
