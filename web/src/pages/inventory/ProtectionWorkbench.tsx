import { Alert, Button, Card, Drawer, Input, Select, Space, Table, Tag } from 'antd';
import { useState } from 'react';
import { invokeRead } from '../../api/commands';
import type { StockRow } from '../../api/console';
import { useSession } from '../../app/session-context';
import { useConsoleQuery } from '../../components/console/useConsoleQuery';
import { ObjectPicker } from '../../components/console/ObjectPicker';
import { OperationForm } from '../../components/console/OperationForm';
import { DetailPanel } from './IncidentsPage';
import { options } from './incidentFacts';
import { releaseBody, type Hold } from './protectionFacts';

const reasons: Record<string, string> = {
  inspection: '待核查', stock_check: '库存复核', customer_request: '货主要求', audit: '审计保留',
};
const labels: Record<string, string> = {
  manual: '人工冻结', count: '盘点保护', incident: '异常隔离', controlled: '其他业务保护',
};
const states = { open: '仍在冻结', released: '已解冻' };
const rules = [{ required: true, message: '请填写此项' }];
const reason = { name: 'reason_code', label: '冻结原因', rules,
  render: () => <Select options={options(reasons)} /> };
const change = 'CAP-IE-002';

export function FreezeItem({ row, done }: { row: StockRow; done: () => void }) {
  const { session, can } = useSession();
  if (!can('count.write') || !row.owner_id || !(Number(row.on_hand) > 0)) return null;
  return <OperationForm clearOnClose capabilityId={change} title="冻结库存" buttonLabel="人工冻结"
    buttonProps={{ size: 'small' }}
    description={<>{row.owner_code} · {row.sku} · {row.location_code} · 批次 {row.lot_code ?? '无'} ·
      序列 {row.serial_no ?? '无'} · 容器 {row.hu_code ?? '散件'}。仅冻结此行尚未被占用的数量，责任人为本人。</>}
    base={{ action: 'freeze', freeze_scope: 'identity', identity_id: row.identity_id,
      location_id: row.location_id, responsible: session?.principal_id }}
    fields={[reason, { name: 'qty', label: '冻结数量', rules,
      render: () => <Input maxLength={21} addonAfter={row.uom} /> }]} onDone={done} />;
}

function Range({ kind, done }: { kind: 'hu' | 'location'; done: () => void }) {
  const { scope, session } = useSession();
  const title = kind === 'hu' ? '整容器冻结' : '整库位冻结';
  return <OperationForm clearOnClose title={title} buttonLabel={title} capabilityId={change}
    buttonProps={{ size: 'small', disabled: !scope.warehouseId }}
    description="覆盖所选对象内所有货主的空闲数量，含下级容器。须有完整授权。责任人为本人，提交前请核对整个范围。"
    base={{ action: 'freeze', freeze_scope: kind, responsible: session?.principal_id }}
    fields={[{ name: kind + '_id', label: kind === 'hu' ? '容器' : '库位', rules,
      render: () => <ObjectPicker kind={kind} warehouseId={scope.warehouseId}
        ownerId={kind === 'hu' ? scope.ownerId : undefined} /> }, reason]} onDone={done} />;
}

function Release({ row, done }: { row: Hold; done: () => void }) {
  return <OperationForm clearOnClose capabilityId={change} title="办理解冻" buttonLabel="办理解冻"
    buttonProps={{ size: 'small' }}
    description={<>{row.owner} · {row.sku} · {row.location} · 批次 {row.lot ?? '无'} ·
      容器 {row.hu ?? '散件'}。本笔剩余 {row.remaining} {row.uom}，请核对实际解冻数量。</>}
    fields={[{ name: 'qty', label: '解冻数量', rules, initialValue: row.remaining,
      render: () => <Input maxLength={21} addonAfter={row.uom} /> }]}
    payload={v => releaseBody(row, String(v.qty))} onDone={done} />;
}

function ProtectionList() {
  const { scope } = useSession();
  const [incident, select] = useState<number>();
  const query = useConsoleQuery(async (token, filters) =>
    (await invokeRead<{ rows: Hold[]; total: number }>(token, 'CAP-INV-017', {
      ...filters, owner_id: scope.ownerId ?? undefined,
    })).result, { initial: { state: 'open' } });
  return <Card title="冻结与释放记录" size="small" extra={<Space>
    <Range kind="location" done={query.reload} /><Range kind="hu" done={query.reload} />
  </Space>}>
    <p>按库存行冻结请前往库存查询。按容器或库位冻结请先选择仓库。盘点和异常等业务保护须从原业务处理。</p>
    <Space wrap style={{ marginBottom: 12 }}>
      <Input.Search placeholder="物料、库位、批次、序列号、容器或责任人" style={{ width: 355 }}
        allowClear maxLength={64} onSearch={search => query.apply({ ...query.applied, search })} />
      <Select options={options(states)} defaultValue="open" allowClear style={{ width: 135 }}
        placeholder="全部状态" onChange={state => query.apply({ ...query.applied, state })} />
      <Button size="small" onClick={query.reload}>刷新记录</Button>
    </Space>
    {query.error && <Alert type="error" message={query.error} />}
    <Table<Hold> rowKey="hold_id" dataSource={query.rows.rows ?? []} loading={query.loading}
      size="small" scroll={{ x: 1440 }} pagination={{ total: query.total, current: query.page + 1,
        pageSize: query.pageSize, onChange: p => query.setPage(p - 1), showSizeChanger: false,
        showTotal: n => '共 ' + n + ' 笔' }}
      columns={[
        { title: '仓库 / 货主', fixed: 'left', width: 160, render: (_, r) => <>{r.warehouse}<br />{r.owner}</> },
        { title: '物料 / 库位', width: 180, render: (_, r) => <>{r.sku}<br />{r.location}</> },
        { title: '批次 / 序列 / 容器', render: (_, r) => [r.lot, r.serial, r.hu].filter(Boolean).join(' / ') || '散件' },
        { title: '来源', render: (_, r) => <>{labels[r.source]}<br />
          {r.reason && (Object.hasOwn(reasons, r.reason) ? reasons[r.reason] : r.reason)}</> },
        { title: '责任人', dataIndex: 'responsible' },
        { title: '冻结时间', render: (_, r) => new Date(r.created_at).toLocaleString() },
        { title: '原始数量', render: (_, r) => r.qty + ' ' + r.uom },
        { title: '已释放', dataIndex: 'released' }, { title: '剩余', dataIndex: 'remaining' },
        { title: '状态', render: (_, r) => <><Tag>{states[r.state]}</Tag>
          {r.released_at && new Date(r.released_at).toLocaleString()}</> },
        { title: '办理', fixed: 'right', width: 144, render: (_, r) => r.incident_id
          ? <Button type="link" size="small" onClick={() => select(r.incident_id)}>{r.reference}</Button>
          : r.state === 'open' && r.source === 'manual' && <Release row={r} done={query.reload} /> },
      ]} />
    <Drawer title="异常调查与处置" open={!!incident} width="min(980px, 95vw)" onClose={() => select(undefined)}>
      {incident && <DetailPanel key={incident} id={incident} reload={query.reload} />}
    </Drawer>
  </Card>;
}

export function ProtectionWorkbench() {
  const { can, scopeGeneration } = useSession();
  return can('count.write') ? <ProtectionList key={scopeGeneration} /> :
    <Alert type="info" message="请联系有冻结管理权限的岗位核查保护明细。" />;
}
