import {operation} from '../approvals/operation';
import { Alert, Card, Col, Drawer, Row, Space, Spin, Table, Typography } from 'antd';
import { useCallback, useEffect, useMemo, useState } from 'react';
import { RiskDesk } from './RiskDesk';
import { Link } from 'react-router-dom';
import { useSession } from '../../app/session-context';
// The dashboard is a read: it must not create a pending business command.
import { invokeRead } from '../../api/commands';
import { describeError } from '../../api/errors';
import { Quantity } from '../../components/Quantity';
import { StatusTag, kindLabel } from '../../components/StatusTag';
import { EmptyState } from '../../components/EmptyState';
import { Page } from '../../components/Page';

interface Sample {
  identity_id?: number;
  sku?: string;
  product_name?: string;
  location_code?: string;
  uom?: string;
  on_hand?: string;
  reserved?: string;
  held?: string;
  quality_status?: string;
  receipt_id?: number;
  receipt_no?: string;
  task_id?: number;
  task_no?: string;
  kind?: string;
  state?: string;
  assigned_to?: string;
  order_id?: number;
  order_no?: string;
  transit_id?: number;
  qty?: string;
  from_location_code?: string;
  to_location_code?: string;
  id?: number;
  approval_id?: string;
  capability_id?: string;
  requested_by?: string;
}

interface Overview {
  stock: { identities: number; locations: number; units: string[]; sample: Sample[] };
  receipts: { open: number; sample: Sample[] };
  tasks: {
    open: number;
    by_kind: Record<string, number>;
    putaway: number;
    pick: number;
    exception: number;
    sample: Sample[];
  };
  outbound: { open: number; sample: Sample[] };
  in_transit: { open: number; sample: Sample[] };
  exceptions: {
    position_mismatches: number;
    stalled_tasks: number;
    sample: Sample[];
  };
  approvals: { pending: number; sample: Sample[] };
  protected: { by_uom: { uom: string; qty: string }[]; total: string };
}

type KpiKey = 'stock' | 'receipts' | 'putaway' | 'pick' | 'transit' | 'exceptions' | 'approvals' | 'held';

export function DashboardPage() {
  const {scopeGeneration}=useSession();
  return <Shift key={scopeGeneration}/>;
}

function Shift() {
  const { token, scope, can, scopeGeneration } = useSession();
  const [data, setData] = useState<Overview | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [openKpi, setOpenKpi] = useState<KpiKey | null>(null);

  const canRead = can('stock.read') && can('task.read');

  const load = useCallback(async () => {
    if (!canRead || !token || scope.warehouseId === null) {
      setData(null);
      setLoading(false);
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const payload: Record<string, unknown> = { warehouse_id: scope.warehouseId, limit: 20 };
      if (scope.ownerId !== null) payload.owner_id = scope.ownerId;
      const response = await invokeRead<{ result: Overview }>(token, 'CAP-RPT-001', payload);
      setData(response.result.result);
    } catch (cause) {
      setError(describeError(cause));
      setData(null);
    } finally {
      setLoading(false);
    }
  }, [canRead, token, scope.warehouseId, scope.ownerId]);

  useEffect(() => {
    void load();
  }, [load]);

  const tiles = useMemo(() => {
    if (!data) return [];
    const exception = data.exceptions.position_mismatches + data.tasks.exception;
    return [
      { key: 'stock' as KpiKey, label: '库存身份（有货）', value: String(data.stock.identities),
        hint: `${data.stock.locations} 个库位 · ${data.stock.units.join('/') || '—'}` },
      { key: 'receipts' as KpiKey, label: '待收货单据', value: String(data.receipts.open),
        hint: '待到货 / 已到货 / 收货中' },
      { key: 'putaway' as KpiKey, label: '待上架任务', value: String(data.tasks.putaway),
        hint: '上架未完成' },
      { key: 'pick' as KpiKey, label: '待拣货任务', value: String(data.tasks.pick),
        hint: '拣货未完成' },
      { key: 'transit' as KpiKey, label: '在途保护中', value: String(data.in_transit.open),
        hint: '在途 / 丢失' },
      { key: 'exceptions' as KpiKey, label: '异常', value: String(exception),
        hint: `位置异常 ${data.exceptions.position_mismatches} · 停滞 ${data.tasks.exception}` },
      { key: 'approvals' as KpiKey, label: '待审批', value: String(data.approvals.pending),
        hint: '待处理' },
      { key: 'held' as KpiKey, label: '保护数量（按单位）',
        value: data.protected.by_uom.map((item) => `${item.qty} ${item.uom}`).join(' / ') || '0',
        hint: '冻结/占用，不参与分配；不同单位不相加' },
    ];
  }, [data]);

  const drawerBody = useMemo(() => {
    if (!data || !openKpi) return null;
    if (openKpi === 'stock') {
      return (
        <Table size="small" rowKey={(row) => `${row.identity_id}-${row.location_code}`}
          dataSource={data.stock.sample} pagination={false}
          columns={[
            { title: '物料', render: (_, row) => `${row.sku} ${row.product_name ?? ''}` },
            { title: '库位', dataIndex: 'location_code' },
            { title: '质量', dataIndex: 'quality_status' },
            { title: '现有', render: (_, row) => <Quantity value={row.on_hand} uom={row.uom} /> },
            { title: '预占', render: (_, row) => <Quantity value={row.reserved} uom={row.uom} /> },
            { title: '冻结', render: (_, row) => <Quantity value={row.held} uom={row.uom} /> },
          ]}
          locale={{ emptyText: <EmptyState text="当前作用域没有库存" /> }} />
      );
    }
    if (openKpi === 'receipts') {
      return (
        <Table size="small" rowKey="receipt_id" dataSource={data.receipts.sample} pagination={false}
          columns={[
            { title: '收货单号', dataIndex: 'receipt_no' },
            { title: '状态', render: (_, row) => <StatusTag state={row.state} /> },
          ]}
          locale={{ emptyText: <EmptyState text="没有待收货单据" /> }} />
      );
    }
    if (openKpi === 'transit') {
      return (
        <Table size="small" rowKey="transit_id" dataSource={data.in_transit.sample} pagination={false}
          columns={[
            { title: '任务号', dataIndex: 'task_no' },
            { title: '数量', render: (_, row) => <Quantity value={row.qty} uom={row.uom} /> },
            { title: '来源库位', dataIndex: 'from_location_code' },
            { title: '目的库位', dataIndex: 'to_location_code' },
            { title: '状态', render: (_, row) => <StatusTag state={row.state} /> },
          ]}
          locale={{ emptyText: <EmptyState text="没有在途记录" /> }} />
      );
    }
    if (openKpi === 'approvals') {
      return (
        <Table size="small" rowKey="approval_id" dataSource={data.approvals.sample} pagination={false}
          columns={[
            { title: '审批号', render: (_, row) => <Link to={`/approvals/${row.approval_id}`}>{(row.approval_id ?? '').slice(0, 8)}</Link> },
            { title: '业务操作', render: (_, row) => operation({capability_id:row.capability_id}) },
            { title: '申请人', dataIndex: 'requested_by' },
          ]}
          locale={{ emptyText: <EmptyState text="没有待审批事项" /> }} />
      );
    }
    if (openKpi === 'held') {
      return (
        <Typography.Paragraph>
          当前作用域内的保护数量按计量单位分别为：
          {data.protected.by_uom.length === 0 ? '（无）' : data.protected.by_uom.map((item) => (
            <div key={item.uom}>{item.qty} {item.uom}</div>
          ))}
          冻结明细请在「库存管理 → 保护与冻结」中按库位查看；此处只按计量单位汇总，不同单位不相加。
        </Typography.Paragraph>
      );
    }
    return (
      <Table size="small" rowKey={(row) => String(row.task_id ?? row.id)}
        dataSource={data.tasks.sample} pagination={false}
        columns={[
          { title: '任务号', dataIndex: 'task_no' },
          { title: '类型', dataIndex: 'kind' },
          { title: '状态', render: (_, row) => <StatusTag state={row.state} /> },
          { title: '执行人', dataIndex: 'assigned_to' },
        ]}
        locale={{ emptyText: <EmptyState text="没有进行中的任务" /> }} />
    );
  }, [data, openKpi]);

  if (!canRead) {
    return (
      <Page title="运营工作台">
        <RiskDesk key={scopeGeneration} />
        <Alert type="info" showIcon message="库存和作业综合概况需同时具备两类业务读权。" />
      </Page>
    );
  }

  return (
    <Page title="运营工作台" breadcrumb={['运营工作台']}
      description="按当前仓库和货主查看库存、任务与审批。选择指标查看明细。">
      <RiskDesk key={scopeGeneration} />
      {scope.warehouseId === null && (
        <Alert type="info" showIcon message="尚未选择仓库：请在顶部作用域中选择仓库。" />
      )}
      {error && <Alert type="error" showIcon message={error} style={{ marginBottom: 12 }} />}
      <Spin spinning={loading}>
        {data ? (
          <Space direction="vertical" size={16} style={{ width: '100%' }}>
            <div className="ffwms-kpi-grid">
              {tiles.map((tile) => (
                <Card key={tile.key} className="ffwms-kpi" variant="outlined" role="button"
                  tabIndex={0} onClick={() => setOpenKpi(tile.key)}
                  onKeyDown={(event) => { if (event.key === 'Enter') setOpenKpi(tile.key); }}>
                  <div className="ffwms-kpi-value">{tile.value}</div>
                  <div className="ffwms-kpi-label">{tile.label}</div>
                  <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                    {tile.hint}
                  </Typography.Text>
                </Card>
              ))}
            </div>
            <Row gutter={16}>
              <Col xs={24} lg={12}>
                <Card variant="outlined" title="任务分布"
                  extra={<Link to="/tasks">任务中心</Link>}>
                  {Object.keys(data.tasks.by_kind).length === 0 ? (
                    <EmptyState text="当前没有进行中的任务" />
                  ) : (
                    Object.entries(data.tasks.by_kind).map(([kind, count]) => (
                      <div key={kind} style={{ display: 'flex', justifyContent: 'space-between' }}>
                        <Typography.Text>{kindLabel(kind)}</Typography.Text>
                        <Typography.Text strong>{count}</Typography.Text>
                      </div>
                    ))
                  )}
                </Card>
              </Col>
              <Col xs={24} lg={12}>
                <Card variant="outlined" title="异常与审批" extra={<Link to="/approvals">审批中心</Link>}>
                  <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                    <Typography.Text>位置异常</Typography.Text>
                    <Typography.Text strong>{data.exceptions.position_mismatches}</Typography.Text>
                  </div>
                  <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                    <Typography.Text>停滞任务</Typography.Text>
                    <Typography.Text strong>{data.tasks.exception}</Typography.Text>
                  </div>
                  <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                    <Typography.Text>待审批</Typography.Text>
                    <Typography.Text strong>{data.approvals.pending}</Typography.Text>
                  </div>
                </Card>
              </Col>
            </Row>
          </Space>
        ) : (
          !loading && !error && <EmptyState text="当前作用域没有可展示的数据" />
        )}
      </Spin>
      <Drawer open={openKpi !== null} onClose={() => setOpenKpi(null)} width={780}
        title="记录样本" destroyOnClose>
        <Typography.Paragraph type="secondary" style={{ fontSize: 12 }}>
          仅列出前 20 条。查看完整列表与执行操作，请进入对应工作台。
        </Typography.Paragraph>
        {drawerBody}
      </Drawer>
    </Page>
  );
}
