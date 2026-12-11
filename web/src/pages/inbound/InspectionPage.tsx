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
import { Alert, Button, Card, Space, Table, Tag, Typography } from 'antd';
import { useState } from 'react';
import { Page } from '../../components/Page';
import { StatusTag } from '../../components/StatusTag';
import { Quantity } from '../../components/Quantity';
import { ObjectPicker } from '../../components/console/ObjectPicker';
import { OperationForm } from '../../components/console/OperationForm';
import { useConsoleQuery } from '../../components/console/useConsoleQuery';
import { useCapabilityRead } from '../../components/console/useCapabilityRead';
import { usePageBusinessContext } from '../../copilot/page-context';
import { useSession } from '../../app/session-context';
import { loadStock, type StockRow } from '../../api/console';

const PENDING_STATES = ['QUARANTINE', 'BLOCKED'];

export function InspectionPage() {
  const { scope, can } = useSession();
  const [selected, setSelected] = useState<StockRow | null>(null);
  usePageBusinessContext({
    module: 'inspection',
    warehouseId: scope.warehouseId,
    ownerId: scope.ownerId,
    subject: selected ? { kind: 'stock', id: selected.identity_id,
      label: `${selected.sku ?? selected.product_id} @ ${selected.location_code ?? ''}`,
      state: selected.quality_status } : undefined,
  });

  const query = useConsoleQuery(
    (token, filters) => loadStock(token, { ...filters, quality_status: PENDING_STATES }),
    { pageSize: 50 },
  );
  const rows = (query.rows as { rows?: StockRow[] }).rows ?? [];

  return (
    <Page
      title="待检与质量处置"
      breadcrumb={['仓储作业', '待检']}
      description="待检与隔离库存是「存在但不可分配」的库存：这里登记质检结论，数量不变、状态改变并留下转换记录。"
    >
      <Card
        size="small"
        title={`待检队列（${query.total}）`}
        extra={<Button size="small" onClick={() => void query.reload()}>刷新</Button>}
      >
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
            onChange: (page) => query.setPage(page - 1),
          }}
          rowSelection={{
            type: 'radio',
            selectedRowKeys: selected ? [`${selected.identity_id}-${selected.location_id}`] : [],
            onChange: (_keys, selectedRows) => setSelected(selectedRows[0] ?? null),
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
                <Tag color={value === 'QUARANTINE' ? 'gold' : 'red'}>{value ?? '—'}</Tag>
              ) },
            { title: '数量', width: 130,
              render: (_: unknown, row) => <Quantity value={row.on_hand} uom={row.uom} /> },
            { title: '可分配', width: 110,
              render: (_: unknown, row) => <Quantity value={row.allocatable} uom={row.uom} /> },
            { title: '身份', dataIndex: 'identity_id', width: 90 },
          ]}
        />
        <Typography.Paragraph type="secondary" style={{ fontSize: 12, marginTop: 8 }}>
          待检库存不会显示为可用库存：`可分配` 为 0 是质量门禁的结果，不是数据缺失。
        </Typography.Paragraph>
      </Card>

      {selected && (
        <Card size="small" style={{ marginTop: 12 }}
          title={`处置 ${selected.sku ?? selected.product_id} · ${selected.location_code ?? ''}`}>
          <QualityDecisionPanel row={selected} onChanged={() => void query.reload()} />
        </Card>
      )}

      <Card size="small" style={{ marginTop: 12 }} title="质量转换记录">
        <QualityHistory />
      </Card>

      {!can('return.quality') && (
        <Alert style={{ marginTop: 12 }} type="info" showIcon
          message="当前账号没有质检权限（return.quality）"
          description="可以查看待检队列与历史，但不能做出质量决定。" />
      )}
    </Page>
  );
}

function QualityDecisionPanel({ row, onChanged }: { row: StockRow; onChanged: () => void }) {
  const open = row.quality_status === 'QUARANTINE';
  return (
    <Space direction="vertical" style={{ width: '100%' }} size={8}>
      <Space wrap size={16}>
        <Typography.Text>在手 <Quantity value={row.on_hand} uom={row.uom} /></Typography.Text>
        <Typography.Text>当前状态 <StatusTag state={row.quality_status} /></Typography.Text>
        <Typography.Text>可分配 <Quantity value={row.allocatable} uom={row.uom} /></Typography.Text>
      </Space>
      <Space wrap>
        {open ? (
          <OperationForm
            capabilityId="CAP-RET-005"
            title={`部分放行 ${row.sku ?? row.product_id}`}
            buttonLabel="放行（可指定数量）"
            buttonProps={{ type: 'primary', size: 'small' }}
            base={{ identity_id: row.identity_id, location_id: row.location_id, approve: true }}
            description="放行是守恒身份转换：数量不变，质量状态改为可用并记录转换。只填部分数量即部分放行，余量仍在待检。"
            fields={[
              { name: 'qty', label: '放行数量（留空为全部）', initialValue: row.on_hand },
              { name: 'reason', label: '质检结论', rules: [{ required: true, message: '需要结论' }] },
            ]}
            payload={(values) => ({
              identity_id: row.identity_id,
              location_id: row.location_id,
              qty: String(values.qty),
              approve: true,
              reason: values.reason,
            })}
            onDone={onChanged}
          />
        ) : (
          <Typography.Text type="secondary">该库存已不是待检状态。</Typography.Text>
        )}
        <OperationForm
          capabilityId="CAP-RET-005"
          title={`维持隔离 ${row.sku ?? row.product_id}`}
          buttonLabel="拒绝并维持隔离"
          buttonProps={{ size: 'small', danger: true }}
          base={{ identity_id: row.identity_id, location_id: row.location_id, approve: false }}
          description="拒绝不会改变数量，也不会释放库存；不合格品随后进入供应商退货、冻结或报废流程。"
          fields={[
            { name: 'qty', label: '数量', initialValue: row.on_hand },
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
        />
        <OperationForm
          capabilityId="CAP-IE-002"
          title="冻结不合格库存"
          buttonLabel="冻结"
          buttonProps={{ size: 'small' }}
          base={{ action: 'freeze', scope: 'identity', identity_id: row.identity_id,
            location_id: row.location_id }}
          description="冻结建立真实占用，防止不合格品被误分配。"
          fields={[
            { name: 'qty', label: '冻结数量', initialValue: row.on_hand,
              rules: [{ required: true, message: '需要数量' }] },
            { name: 'reason_code', label: '原因代码', initialValue: 'quality',
              rules: [{ required: true, message: '需要原因' }] },
            { name: 'responsible', label: '责任人', rules: [{ required: true, message: '需要责任人' }] },
          ]}
          payload={(values) => ({ ...values, qty: String(values.qty), action: 'freeze',
            scope: 'identity', identity_id: row.identity_id,
            location_id: row.location_id })}
          onDone={onChanged}
        />
      </Space>
      <Typography.Text type="secondary" style={{ fontSize: 12 }}>
        不合格品的后续处置：供应商退货或报废（逆向物流页，需独立审批），或冻结后等待质量决定。
      </Typography.Text>
    </Space>
  );
}

function QualityHistory() {
  const [identityId, setIdentityId] = useState<number | null>(null);
  const { data, error } = useCapabilityRead<Record<string, unknown>[]>(
    'CAP-IE-003', identityId ? { action: 'history', identity_id: identityId } : null,
    (result) => (Array.isArray(result) ? result as Record<string, unknown>[]
      : ((result as { transitions?: Record<string, unknown>[] }).transitions ?? [])),
  );
  return (
    <>
      <Space style={{ marginBottom: 8 }}>
        <Typography.Text type="secondary">按库存身份查看转换记录：</Typography.Text>
        <ObjectPicker kind="product" placeholder="先选物料" />
        <input className="ant-input" style={{ width: 160 }} placeholder="库存身份编号"
          onChange={(event) => setIdentityId(event.target.value ? Number(event.target.value) : null)} />
      </Space>
      {error && <Alert type="warning" showIcon message={error} />}
      <Table
        size="small"
        rowKey={(row) => String(row.id)}
        pagination={false}
        dataSource={data ?? []}
        columns={[
          { title: '时间', dataIndex: 'created_at', width: 170,
            render: (value: string | null) => value?.replace('T', ' ').slice(0, 19) ?? '—' },
          { title: '从', dataIndex: 'from_status', width: 120 },
          { title: '到', dataIndex: 'to_status', width: 120 },
          { title: '数量', dataIndex: 'qty', width: 100 },
          { title: '单位', dataIndex: 'uom', width: 70 },
          { title: '来源', dataIndex: 'source_type', width: 120 },
          { title: '审批', dataIndex: 'approval_id', width: 100,
            render: (value: number | null) => value ?? '—' },
          { title: '原因', dataIndex: 'reason' },
        ]}
      />
    </>
  );
}
