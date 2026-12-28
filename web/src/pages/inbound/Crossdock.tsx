import { useState } from 'react';
import { Alert, Button, Card, Input, Pagination, Space } from 'antd';
import { useCapabilityRead } from '../../components/console/useCapabilityRead';
import { OperationForm } from '../../components/console/OperationForm';
import { useSession } from '../../app/session-context';
import type { PutawayDemandRow } from '../../api/console';

type Choice = {
  order_id: number; line_no: number; order_no: string; stage: string; staging_location_id: number;
  remaining: string; maximum: string; reason: string | null; lot_code: string | null;
};

export function Crossdock({ demand, refresh }: { demand: PutawayDemandRow; refresh: () => void }) {
  const [show, setShow] = useState(false);
  const [search, setSearch] = useState('');
  const [page, setPage] = useState(1);
  const { can } = useSession();
  const base = { warehouse_id: demand.warehouse_id, owner_id: demand.owner_id, demand_id: demand.id };
  const { data, loading, error } = useCapabilityRead<{ rows: Choice[]; total: number }>(
    'CAP-XD-001', show ? { ...base, search, limit: 5, offset: (page - 1) * 5 } : null);
  if (!demand.owner_id || !can('stock.read') || !can('outbound.read')) return null;
  return <div style={{ marginTop: 10 }}>
    <Button onClick={() => setShow(!show)}>{show ? '收起越库需求' : '查找越库需求'}</Button>
    {show && <Card size="small" title="收货直达发运暂存位" style={{ marginTop: 10 }}>
      <Space direction="vertical" style={{ width: '100%' }}>
        <span>{demand.receipt_no} · {demand.sku} · {demand.location_code} · 待处理 {demand.qty} {demand.uom}</span>
        <Input.Search placeholder="出库单号或客户参考号" allowClear maxLength={64}
          onSearch={q => { setPage(1); setSearch(q.trim()); }} />
        {loading ? '正在核对…' : error ? <Alert type="warning" message={error} /> :
          data && !data.rows.length ? '没有匹配的待分配行，请核对物料、货主及指定暂存位。' :
          data?.rows.map(r => <Card key={r.order_id + '-' + r.line_no} size="small">
            <Space wrap>
              <strong>{r.order_no} 第 {r.line_no} 行</strong>
              <span>余需 {r.remaining} {demand.uom} · 暂存位 {r.stage}</span>
              {r.lot_code && <span>指定批次 {r.lot_code}</span>}
              {r.reason || (can('outbound.allocate') && can('outbound.reserve') &&
                <OperationForm capabilityId="CAP-XD-002" buttonLabel="绑定并预占" title="绑定越库需求" clearOnClose
                  description={<span>{demand.receipt_no} 的 {demand.sku} 从 {demand.location_code} 供应 {r.order_no} 第 {r.line_no} 行。
                    本步只做预占，后续到出库单创建拣货任务，现场核对后移至 {r.stage}。</span>}
                  base={{ ...base, identity_id: demand.identity_id, order_id: r.order_id,
                    line_no: r.line_no, staging_location_id: r.staging_location_id }}
                  fields={[{ name: 'qty', label: '越库数量（' + demand.uom + '）', initialValue: r.maximum,
                    render: () => <Input inputMode="decimal" />, rules: [{ required: true }] }]}
                  onDone={refresh} />)}
            </Space>
          </Card>)}
        {data && data.total > 5 && <Pagination current={page} pageSize={5} showSizeChanger={false}
          total={data.total} onChange={setPage} />}
      </Space>
    </Card>}
  </div>;
}
