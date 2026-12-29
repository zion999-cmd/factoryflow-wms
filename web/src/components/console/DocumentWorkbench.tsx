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
import {ViewMenu,Selection,type OrderView} from './OrderViews';
import {useSession} from '../../app/session-context';
import { useState, type ReactNode, type Key } from 'react';

export interface WorkbenchProps<Row> {
  title: string;
  view?:OrderView;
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
  view, title, description, filters, columns, rows, total, loading, error, page, pageSize, onPage,
  onPageSize, rowKey, detail, detailTitle, extra, empty, rowWarning, onSelect,
}: WorkbenchProps<Row>) {
  const {scopeGeneration}=useSession();
  const [hidden,hide]=useState<string[]>([]);
  const identity=JSON.stringify([scopeGeneration,view?.kind,view?.filters]);
  const [selection,select]=useState<{identity:string;keys:Key[]}>({identity,keys:[]});
  if(selection.identity!==identity)select({identity,keys:[]});
  const keys=selection.identity===identity?selection.keys:[];
  const optional=columns.flatMap((c,i)=>i>0&&typeof c.title==='string'&&!/操作|状态|单号/.test(c.title)?[c.title]:[]);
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
      {(optional.length>0||view)&&<div className="ffListControls">
        <ViewMenu view={view} hidden={hidden} optional={optional} hide={hide}/>
        {view&&keys.length>0&&<Selection key={identity+JSON.stringify(keys)} view={view} ids={keys} clear={()=>select({identity,keys:[]})}/>}
      </div>}
      <Table<Row>
        rowSelection={view?{selectedRowKeys:keys,preserveSelectedRowKeys:true,fixed:true,hideSelectAll:true,
          getCheckboxProps:row=>({disabled:loading||(keys.length>=20&&!keys.includes(rowKey(row)))}),
          onChange:next=>{if(next.length<=20)select({identity,keys:next})}}:undefined}
        size="small"
        rowKey={rowKey}
        loading={loading}
        dataSource={rows}
        rowClassName={()=>view?"orderLine":""}
        className="documentList"
        columns={columns.filter(c=>typeof c.title!=='string'||!optional.includes(c.title)||!hidden.includes(c.title)).map((column,index)=>({
          ...column,
          ...(view&&index===0?{fixed:'left' as const}:{}),
          onCell:(row:Row,n?:number)=>({
            style:undefined,
            ...column.onCell?.(row,n),
            'data-field':typeof column.title==='string'?column.title:undefined,
          }),
        }))}
        scroll={{ x: 'max-content' }}
        locale={{ emptyText: <Empty description={empty ?? '没有符合条件的单据'} /> }}
        onRow={(row) => ({
          tabIndex: detail?0:undefined,
          onKeyDown:e=>{if(e.target===e.currentTarget&&e.key==='Enter'&&detail){
            setOpenKey(rowKey(row));onSelect?.(row);
          }},
          onClick: (event) => {
            if (!detail||event.target instanceof window.Element && event.target.closest('.ant-table-selection-column,button,a')) return;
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
