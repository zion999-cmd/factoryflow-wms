/**
 * Inspection workspace (P0006.3 §5.2).
 *
 * Quarantined stock is stock that exists but may not be allocated, so it needs its own screen: the
 * warehouse team works a queue of quarantined identities, decides each one, and sees the result in
 * the stock balance. Anything that still needs an approval shows the approval state instead of a
 * fake "released" label.
 *
 * Nothing here changes on-hand quantity: a quality decision is a *conserving* status transition
 * (`CAP-RET-005`), recorded in `quality_transition`.
 */
import { Alert, Button, Card, Select, Space, Table, Tag, Typography } from 'antd';
import { useState } from 'react';
import { Page } from '../../components/Page';
import { StatusTag } from '../../components/StatusTag';
import { Quantity } from '../../components/Quantity';
import { ObjectPicker } from '../../components/console/ObjectPicker';
import { OperationForm } from '../../components/console/OperationForm';
import { useConsoleQuery } from '../../components/console/useConsoleQuery';
import { InspectionForm } from './InspectionForm';
import { inspectionText } from './inspectionFacts';
import { qualityName } from './putawayFacts';
import { usePageBusinessContext } from '../../copilot/page-context';
import { useSession } from '../../app/session-context';
import { loadReport, loadStock, type StockRow } from '../../api/console';

const PENDING_STATES = ['QUARANTINE', 'BLOCKED'];

export function InspectionPage() {
  const { scopeGeneration } = useSession();
  return <InspectionWork key={scopeGeneration} />;
}

function InspectionWork() {
  const { scope, can } = useSession();
  const [key, setKey] = useState<string>();
  const queryHistory = useConsoleQuery(
    (token, filters) => loadReport(token, 'quality', { ...filters, owner_id: scope.ownerId }),
    { pageSize: 15 },
  );
  const refresh = () => {
    setKey(undefined);
    void query.reload();
    void queryHistory.reload();
  };
  const query = useConsoleQuery(
    (token, filters) => loadStock(token, { ...filters, owner_id: scope.ownerId, quality_status: PENDING_STATES }),
    { pageSize: 50 },
  );
  const rows = query.rows.rows ?? [];
  const selected = rows.find(row => row.identity_id + '-' + row.location_id === key);
  usePageBusinessContext({
    module: 'inspection',
    warehouseId: scope.warehouseId,
    ownerId: scope.ownerId,
    subject: selected ? { kind: 'stock', id: selected.identity_id,
      label: `${selected.sku ?? selected.product_id} @ ${selected.location_code ?? ''}`,
      state: selected.quality_status } : undefined,
  });


  return (
    <Page
      title="待检与质量处置"
      breadcrumb={['仓储作业', '待检']}
      description="待检与隔离库存是「存在但不可分配」的库存：这里登记质检结论，数量不变、状态改变并留下转换记录。"
    >
      <Card
        size="small"
        title={`待检队列（${query.total}）`}
        extra={<Button size="small" onClick={refresh}>刷新</Button>}
      >
        <Space wrap style={{ marginBottom: 8 }}>
          <ObjectPicker kind="product" placeholder="按物料查待检及隔离库存" style={{ width: 270 }}
            ownerId={scope.ownerId} value={query.applied.product_id as number | null}
            onChange={product => { setKey(undefined); query.apply({ ...query.applied, product_id: product }); }} />
          <ObjectPicker kind="location" placeholder="按库位筛选" style={{ width: 240 }}
            warehouseId={scope.warehouseId} value={query.applied.location_id as number | null}
            onChange={location => { setKey(undefined); query.apply({ ...query.applied, location_id: location }); }} />
        </Space>
        {query.error && <Alert type="error" showIcon message={query.error} />}
        <Table<StockRow>
          size="small"
          rowKey={(row) => `${row.identity_id}-${row.location_id}`}
          loading={query.loading}
          dataSource={rows}
          pagination={{
            current: query.page + 1,
            pageSize: query.pageSize,
            total: query.total,
            showTotal: (count) => `共 ${count} 条（已按筛选条件统计）`,
            showSizeChanger: false,
            onChange: (page) => { setKey(undefined); query.setPage(page - 1); },
          }}
          rowSelection={{
            type: 'radio',
            selectedRowKeys: selected ? [`${selected.identity_id}-${selected.location_id}`] : [],
            onChange: keys => setKey(String(keys[0])),
          }}
          columns={[
            { title: '物料', width: 170, render: (_: unknown, row) => row.sku ?? row.product_id },
            { title: '货主', dataIndex: 'owner_code', width: 100 },
            { title: '库位', dataIndex: 'location_code', width: 150 },
            { title: '批次', dataIndex: 'lot_code', width: 110,
              render: (value: string | null) => value ?? '—' },
            { title: 'HU', dataIndex: 'hu_code', width: 130,
              render: (value: string | null) => value ?? '散货' },
            { title: '质量状态', dataIndex: 'quality_status', width: 130,
              render: (value: string | null) => (
                <Tag color={value === 'QUARANTINE' ? 'gold' : 'red'}>{qualityName(value)}</Tag>
              ) },
            { title: '数量', width: 130,
              render: (_: unknown, row) => <Quantity value={row.on_hand} uom={row.uom} /> },
            { title: '可分配', width: 110,
              render: (_: unknown, row) => <Quantity value={row.allocatable} uom={row.uom} /> },
            { title: '序列号', dataIndex: 'serial_no', width: 130, render: value => value ?? '—' },
          ]}
        />
        <Typography.Paragraph type="secondary" style={{ fontSize: 12, marginTop: 8 }}>
          待检及隔离库存不可分配。有抽样或全检记录时请使用“登记抽检或全检”。普通处置仅记录结论。
        </Typography.Paragraph>
      </Card>

      {selected && !query.loading && (
        <Card size="small" style={{ marginTop: 12 }}
          title={`处置 ${selected.sku ?? selected.product_id} · ${selected.location_code ?? ''}`}>
          <SelectedInspection key={key} row={selected} onChanged={refresh} />
        </Card>
      )}

      <Card size="small" style={{ marginTop: 12 }} title="质量转换记录">
        <QualityHistory query={queryHistory} />
      </Card>

      {!can('return.quality') && (
        <Alert style={{ marginTop: 12 }} type="info" showIcon
          message="当前账号没有质检权限"
          description="可以查看待检队列与历史，但不能做出质量决定。" />
      )}
    </Page>
  );
}

function SelectedInspection({ row, onChanged }: { row: StockRow; onChanged: () => void }) {
  const selected = useConsoleQuery(
    (token, filters) => loadStock(token, { ...filters, identity_id: row.identity_id, location_id: row.location_id,
      owner_id: row.owner_id, quality_status: PENDING_STATES }),
    { pageSize: 1 },
  );
  if (selected.error) return <Alert type="error" message={selected.error} />;
  if (selected.loading || !selected.rows.rows) return <Typography.Text>正在核实当前库存…</Typography.Text>;
  const current = selected.rows.rows[0];
  if (!current || current.identity_id !== row.identity_id || current.location_id !== row.location_id) {
    return <Alert type="warning" message="所选库存已变更，请刷新待检队列。" />;
  }
  return <QualityDecisionPanel key={current.on_hand} row={current} onChanged={onChanged} />;
}

function QualityDecisionPanel({ row, onChanged }: { row: StockRow; onChanged: () => void }) {
  const { can } = useSession();
  const open = can('return.quality') && row.quality_status === 'QUARANTINE';
  return (
    <Space direction="vertical" style={{ width: '100%' }} size={8}>
      <Space wrap size={16}>
        <Typography.Text>在手 <Quantity value={row.on_hand} uom={row.uom} /></Typography.Text>
        <Typography.Text>当前状态 <StatusTag state={row.quality_status} /></Typography.Text>
        <Typography.Text>可分配 <Quantity value={row.allocatable} uom={row.uom} /></Typography.Text>
      </Space>
      <Space wrap>
        {open && <InspectionForm row={row} onChanged={onChanged} />}
        {open && (
          <OperationForm
            capabilityId="CAP-RET-005"
            title={`部分放行 ${row.sku ?? row.product_id}`}
            buttonLabel="放行（可指定数量）"
            buttonProps={{ size: 'small' }}
            base={{ identity_id: row.identity_id, location_id: row.location_id, approve: true }}
            description="放行是守恒身份转换：数量不变，质量状态改为可用并记录转换。只填部分数量即部分放行，余量仍在待检。"
            fields={[
              { name: 'qty', label: '放行数量（留空为全部）', initialValue: row.on_hand },
              { name: 'reason', label: '质检结论', rules: [{ required: true, message: '需要结论' }] },
            ]}
            payload={(values) => ({
              identity_id: row.identity_id,
              location_id: row.location_id,
              qty: String(values.qty || row.on_hand),
              approve: true,
              reason: values.reason,
            })}
            onDone={onChanged}
          />
        )}
        {open && <OperationForm
          capabilityId="CAP-RET-005"
          title={`维持隔离 ${row.sku ?? row.product_id}`}
          buttonLabel="拒绝并维持隔离"
          buttonProps={{ size: 'small', danger: true }}
          base={{ identity_id: row.identity_id, location_id: row.location_id, approve: false }}
          description="拒绝不会改变数量，也不会释放库存；不合格品随后进入供应商退货、冻结或报废流程。"
          fields={[
            { name: 'qty', label: '数量', initialValue: row.on_hand, rules: [{ required: true }] },
            { name: 'reason', label: '不合格原因', rules: [{ required: true, message: '需要原因' }] },
          ]}
          payload={(values) => ({
            identity_id: row.identity_id,
            location_id: row.location_id,
            qty: String(values.qty),
            approve: false,
            reason: values.reason,
          })}
          onDone={onChanged}
        />}
        {can('count.write') && <OperationForm
          capabilityId="CAP-IE-002"
          title="冻结不合格库存"
          buttonLabel="冻结"
          buttonProps={{ size: 'small' }}
          base={{ action: 'freeze', freeze_scope: 'identity', identity_id: row.identity_id,
            location_id: row.location_id }}
          description="冻结建立真实占用，防止不合格品被误分配。"
          fields={[
            { name: 'qty', label: '冻结数量', initialValue: row.on_hand,
              rules: [{ required: true, message: '需要数量' }] },
            { name: 'reason_code', label: '冻结原因', initialValue: 'quality',
              render: () => <Select options={[{value:'quality',label:'质量不合格'},
                {value:'inspection',label:'待核查'}]}/> },
            { name: 'responsible', label: '责任人', rules: [{ required: true, message: '需要责任人' }] },
          ]}
          payload={(values) => ({ ...values, qty: String(values.qty), action: 'freeze',
            freeze_scope: 'identity', identity_id: row.identity_id,
            location_id: row.location_id })}
          onDone={onChanged}
        />}
      </Space>
      <Typography.Text type="secondary" style={{ fontSize: 12 }}>
        不合格品的后续处置：供应商退货或报废（逆向物流页，需独立审批），或冻结后等待质量决定。
      </Typography.Text>
    </Space>
  );
}

function QualityHistory({ query }: {
  query: ReturnType<typeof useConsoleQuery<Awaited<ReturnType<typeof loadReport>>>>;
}) {
  return (
    <>
      <ObjectPicker kind="product" placeholder="按物料筛选转换记录" style={{ width: 320 }}
        value={query.applied.product_id as number | null}
        onChange={product => query.apply({ product_id: product })} />
      {query.error && <Alert type="warning" showIcon message={query.error} />}
      <Table<Record<string, unknown>>
        size="small"
        rowKey={row => String(row.id)}
        loading={query.loading}
        scroll={{ x: 1560 }}
        pagination={{ current: query.page + 1, pageSize: query.pageSize, total: query.total,
          showSizeChanger: false, onChange: page => query.setPage(page - 1) }}
        dataSource={query.rows.rows ?? []}
        columns={[
          { title: '时间', dataIndex: 'created_at', width: 165,
            render: (value: string | null) => value?.replace('T', ' ').slice(0, 19) ?? '—' },
          { title: '物料', dataIndex: 'sku' },
          { title: '货主', dataIndex: 'owner_code' },
          { title: '库位', dataIndex: 'location_code' },
          { title: '批次 / 序列号 / 容器', width: 165, render: (_, row) =>
            [row.lot_code, row.serial_no, row.hu_code].map(code => String(code ?? '—')).join(' / ') },
          { title: '原状态', dataIndex: 'from_status', render: qualityName },
          { title: '新状态', dataIndex: 'to_status', render: qualityName },
          { title: '数量', dataIndex: 'qty' },
          { title: '单位', dataIndex: 'uom', width: 65 },
          { title: '取样及检验凭据', dataIndex: 'inspection', width: 280, render: inspectionText },
          { title: '经办人', dataIndex: 'actor', render: actor => actor === 'system' ? '未知' : actor },
          { title: '审批依据', dataIndex: 'approval_id', render: value => value ? '已关联' : '—' },
          { title: '原因', dataIndex: 'reason' },
        ]}
      />
    </>
  );
}
