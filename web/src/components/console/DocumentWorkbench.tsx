/**
 * The document workbench shell (P0006.3 §4.1).
 *
 * Every business module uses the same shape - filter row, server-paged table, detail drawer with
 * lines and legal operations - so an operator learns the console once. It is deliberately *not* a
 * dynamic form engine: each page passes its own columns and its own operation components, so the
 * legal actions and their fields stay explicit in the page's code.
 *
 * Two rules it enforces centrally:
 *
 * - a page shows the state the **server** reported; nothing here derives "done" from a 200;
 * - after an operation settles, the table is re-read from the server rather than patched locally.
 */
import {
  Alert, Card, Descriptions, Drawer, Empty, Space, Table, Tag, Typography,
} from 'antd';
import type { ColumnsType } from 'antd/es/table';
import { useState, type ReactNode } from 'react';

export interface WorkbenchProps<Row> {
  title: string;
  description?: string;
  filters?: ReactNode;
  columns: ColumnsType<Row>;
  rows: Row[];
  total: number;
  loading: boolean;
  error: string | null;
  page: number;
  pageSize: number;
  onPage: (page: number) => void;
  onPageSize: (size: number) => void;
  rowKey: (row: Row) => string | number;
  /** detail renderer; receives the row the operator clicked */
  detail?: (row: Row) => ReactNode;
  detailTitle?: (row: Row) => string;
  extra?: ReactNode;
  empty?: string;
  /** rows are highlighted when true (e.g. open variances) */
  rowWarning?: (row: Row) => boolean;
  onRowOpen?: (row: Row) => void;
  /** the row whose drawer is open (lets the page publish it as copilot context) */
  onSelect?: (row: Row | null) => void;
}

export function DocumentWorkbench<Row>({
  title, description, filters, columns, rows, total, loading, error, page, pageSize, onPage,
  onPageSize, rowKey, detail, detailTitle, extra, empty, rowWarning, onSelect,
}: WorkbenchProps<Row>) {
  const [openKey, setOpenKey] = useState<string | number | null>(null);
  const selected = rows.find((row) => rowKey(row) === openKey) ?? null;

  return (
    <Card
      size="small"
      title={<Space>{title}{total > 0 && <Tag>{total}</Tag>}</Space>}
      extra={extra}
      styles={{ body: { paddingTop: 8 } }}
    >
      {description && (
        <Typography.Paragraph type="secondary" style={{ fontSize: 12, marginBottom: 8 }}>
          {description}
        </Typography.Paragraph>
      )}
      {filters && <div className="ffwms-toolbar" style={{ marginBottom: 8 }}>{filters}</div>}
      {error && <Alert type="error" showIcon message="查询失败" description={error} style={{ marginBottom: 8 }} />}
      <Table<Row>
        size="small"
        rowKey={rowKey}
        loading={loading}
        dataSource={rows}
        className="documentList"
        columns={columns.map(column=>({
          ...column,
          onCell:(row:Row,n?:number)=>({
            style:undefined,
            ...column.onCell?.(row,n),
            'data-field':typeof column.title==='string'?column.title:undefined,
          }),
        }))}
        scroll={{ x: 'max-content' }}
        locale={{ emptyText: <Empty description={empty ?? '没有符合条件的单据'} /> }}
        onRow={(row) => ({
          onClick: () => {
            if (!detail) return;
            setOpenKey(rowKey(row));
            onSelect?.(row);
          },
          style: {
            cursor: detail ? 'pointer' : undefined,
            background: rowWarning?.(row) ? '#fffbe6' : undefined,
          },
        })}
        pagination={{
          current: page + 1,
          pageSize,
          total,
          showSizeChanger: true,
          showTotal: (count) => `共 ${count} 条（已按筛选条件统计）`,
          onChange: (next, size) => {
            if (size !== pageSize) onPageSize(size);
            else onPage(next - 1);
          },
        }}
      />
      {detail && selected && (
        <Drawer
          open
          width={960}
          onClose={() => {
            setOpenKey(null);
            onSelect?.(null);
          }}
          title={detailTitle ? detailTitle(selected) : title}
          destroyOnClose
        >
          {detail(selected)}
        </Drawer>
      )}
    </Card>
  );
}

/**
 * The state panel (P0006.3 §4.3): document state, task state, confirmation and posting are four
 * different facts and are shown as four different things.
 */
export function StateFacts({ items }: { items: { label: string; value: ReactNode }[] }) {
  return (
    <Descriptions size="small" column={3} style={{ marginBottom: 12 }}
      items={items.map((item) => ({
        key: item.label,
        label: item.label,
        children: item.value === null || item.value === undefined || item.value === ''
          ? <Tag>—</Tag> : item.value,
      }))} />
  );
}
