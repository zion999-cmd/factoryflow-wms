import { Alert, Card, Input, Space, Table, Typography } from 'antd';
import { useState } from 'react';
import { invokeRead } from '../../api/commands';
import type { StockRow } from '../../api/console';
import { useSession } from '../../app/session-context';
import { ObjectPicker } from '../../components/console/ObjectPicker';
import { OperationForm } from '../../components/console/OperationForm';
import { useConsoleQuery } from '../../components/console/useConsoleQuery';
import { qualityName } from '../inbound/putawayFacts';
import { movementName } from './lotFacts';

export function Retest({ row, done }: { row: StockRow; done: () => void }) {
  const { can } = useSession();
  if (!can('return.quality') || !row.owner_id || !(Number(row.on_hand) > 0)
    || Number(row.reserved) > 0 || Number(row.held) > 0
    || !['AVAILABLE', 'BLOCKED'].includes(row.quality_status ?? '')) return null;
  return <OperationForm clearOnClose capabilityId="CAP-IE-003" title="在库送检" buttonLabel="转待检"
    buttonProps={{ size: 'small' }} onDone={done}
    base={{ action: 'convert', identity_id: row.identity_id, location_id: row.location_id,
      to_status: 'QUARANTINE' }}
    description={<>{row.owner_code} · {row.sku} · {row.location_code} · {row.hu_code || '散件'} ·
      批次 {row.lot_code || '无'} · 序列 {row.serial_no || '无'}。
      本次转入待检，不再参与分配。请在待检与质量处置中登记实检结果。</>}
    payload={values => {
      const reason = String(values.reason ?? '').trim();
      if (!reason || reason.length > 255) throw new Error('请填写送检原因，最多 255 字');
      return { qty: String(values.qty), reason };
    }}
    fields={[
      { name: 'qty', label: '本次送检量（' + row.uom + '）', initialValue: row.on_hand,
        rules: [{ required: true, message: '请核实送检数量' }] },
      { name: 'reason', label: '送检原因',
        rules: [{ required: true, message: '请填写送检原因，最多 255 字' }] },
    ]} />;
}

type Movement = {
  ledger_id: number; sku: string; location_code: string; at: string; movement_type: string;
  qty_change: string; uom: string; quality_status: string;
  balance_after: string | null; current_balance: { on_hand: string } | null;
  task: { task_no: string } | null;
};

export function SerialTrace() {
  const { scopeGeneration, scope } = useSession();
  if (!scope.warehouseId) return <Alert type="info" message="请先选择追溯仓库。" />;
  return <Search key={scopeGeneration} />;
}

function Search() {
  const { scope } = useSession();
  const [owner, setOwner] = useState(scope.ownerId);
  const [product, setProduct] = useState<number | null>(null);
  const [input, setInput] = useState('');
  const [serial, setSerial] = useState('');
  return <Card title="按实物序列号查流水" size="small">
    <Space wrap>
      <ObjectPicker kind="owner" value={owner} placeholder="选择追溯货主" disabled={!!scope.ownerId}
        onChange={(id) => { setOwner(id); setProduct(null); setSerial(''); }} />
      <ObjectPicker kind="product" value={product} ownerId={owner} disabled={!owner}
        placeholder="同号时按物料区分" onChange={(id) => { setProduct(id); setSerial(''); }} />
      <Input.Search allowClear placeholder="输入完整序列号" value={input} enterButton="查询序列"
        disabled={!owner} onChange={e => { setInput(e.target.value); setSerial(''); }}
        onSearch={value => setSerial(value.trim())} />
    </Space>
    <Typography.Paragraph type="secondary">包括已发完物料。结存按该流水的库位和库存身份分别计算。</Typography.Paragraph>
    {owner && serial && <Movements key={JSON.stringify([owner, product, serial])}
      owner={owner} product={product} serial={serial} />}
  </Card>;
}

function Movements({ owner, product, serial }: { owner: number; product: number | null; serial: string }) {
  const query = useConsoleQuery(async (token, filters) => {
    const response = await invokeRead<{ rows: Movement[]; result: { total: number } }>(
      token, 'CAP-INV-001', { ...filters, action: 'ledger', serial_no: serial, owner_id: owner,
        product_id: product ?? undefined });
    return { ...response.result.result, rows: response.result.rows };
  }, { pageSize: 20 });
  if (query.error) return <Alert type="error" message={query.error} />;
  return <Table<Movement> size="small" loading={query.loading} rowKey="ledger_id" scroll={{ x: 1050 }}
    dataSource={query.rows.rows ?? []} pagination={{ current: query.page + 1, pageSize: query.pageSize,
      total: query.total, showSizeChanger: false, onChange: page => query.setPage(page - 1) }}
    columns={[
      { title: '过账时间', render: (_, row) => new Date(row.at).toLocaleString() },
      { title: '物料', dataIndex: 'sku' },
      { title: '库位', dataIndex: 'location_code' },
      { title: '质量', render: (_, row) => qualityName(row.quality_status) },
      { title: '作业', render: (_, row) => movementName(row.movement_type) },
      { title: '变动', render: (_, row) => row.qty_change + ' ' + row.uom },
      { title: '过账后结存', render: (_, row) => row.balance_after ?? '未知' },
      { title: '当前结存', render: (_, row) => row.current_balance?.on_hand ?? '未知' },
      { title: '任务单', render: (_, row) => row.task?.task_no ?? '未关联' },
    ]} />;
}
