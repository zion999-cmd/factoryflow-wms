import { Alert, Button, Card, Select, Space, Table } from 'antd';
import { useState } from 'react';
import type { DesignerStructure, Occupancy, OccupancyRow } from '../../api/designer';
import { useSession } from '../../app/session-context';
import { useCapabilityRead } from '../../components/console/useCapabilityRead';

export function Capacity() {
  const { scope } = useSession();
  const [zone, select] = useState<number>();
  const [offset, page] = useState(0);
  const warehouse_id = scope.warehouseId;
  const structure = useCapabilityRead<DesignerStructure>('CAP-DSN-001', warehouse_id ? { warehouse_id, limit: 1 } : null);
  const size = 50;
  const { data, loading, error, reload } = useCapabilityRead<Occupancy>('CAP-DSN-007', warehouse_id ?
    { warehouse_id, owner_id: scope.ownerId ?? undefined, zone_id: zone, limit: size, offset } : null);
  if (!warehouse_id) return <Alert message="请先选择仓库" />;
  const result = loading ? null : data;
  return <Card title="库位与库区利用" size="small">
    <Space wrap>
      <Select allowClear showSearch optionFilterProp="label" value={zone} placeholder="所有库区" style={{ width: 260 }}
        onChange={id => { select(id); page(0); }} loading={structure.loading}
        options={structure.data?.zones.map(z => ({ value: z.id, label: z.code + ' ' + z.name }))} />
      <Button onClick={() => { void structure.reload(); void reload(); }}>重新核查</Button>
      {result && <>范围共 {result.total} 个库位，可见占用 {result.visible.occupied} 个</>}
    </Space>
    {(error || structure.error) && <Alert type="error" message={error || structure.error} />}
    {result && (result.physical_known && result.occupied != null ? <Alert type="info"
      message={'物理空闲 ' + result.free + ' 个，库位占用率 ' +
        (result.total ? (100 * result.occupied / result.total).toFixed(2) + '%' : '无样本') + '。空闲不代表可上架。'} />
      : <Alert type="warning" message="可见范围有限，无法确认空闲库位及实际占用率。" />)}
    <Table<OccupancyRow> size="small" loading={loading} rowKey="id" dataSource={result?.rows ?? []} scroll={{ x: 'max-content' }}
      pagination={{ current: offset / size + 1, total: data?.total, pageSize: size, showSizeChanger: false,
        onChange: n => page((n - 1) * size) }}
      columns={[
        { title: '库位', dataIndex: 'code' },
        { title: '实际占用', render: (_, r) => ({ occupied: '占用', free: '空闲', unknown: '未知' })[r.physical_occupancy] },
        { title: '容量上限', render: (_, r) => r.capacity == null ? '未声明' : r.capacity + ' ' + (r.capacity_uom ?? '') },
        { title: '容量使用率', render: (_, r) => r.capacity_usage_pct == null ? '未知' : r.capacity_usage_pct + '%' },
        { title: '承重上限（千克）', render: (_, r) => r.max_weight ?? '未声明' },
        { title: '实占层数 / 上限', render: (_, r) => r.stack_max_layers == null ? '—' :
          (r.stack_layers_occupied ?? '未知') + ' / ' + r.stack_max_layers },
        { title: '可见库存', render: (_, r) => r.on_hand_by_uom.map(q => q.qty + ' ' + q.uom).join('、') || '—' },
        { title: '可见装载单元', render: (_, r) => r.hu_codes.join('、') || '—' },
      ]} />
  </Card>;
}
