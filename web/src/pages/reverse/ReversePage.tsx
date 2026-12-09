/**
 * Reverse logistics console (P0006.3 §10).
 *
 * Three flows that must not be merged: a customer return comes **from a real shipment**, a supplier
 * return and a scrap are **authorised postings** (approval first, posting second), and a quality
 * decision is a conserving status conversion. Quarantined stock is shown as quarantined.
 */
import { Alert, Button, Card, Input, Space, Table, Tabs, Tag, Typography } from 'antd';
import { useState } from 'react';
import { Page } from '../../components/Page';
import { usePageBusinessContext } from '../../copilot/page-context';
import { StatusTag } from '../../components/StatusTag';
import { Quantity } from '../../components/Quantity';
import { DocumentWorkbench, StateFacts } from '../../components/console/DocumentWorkbench';
import { ObjectPicker } from '../../components/console/ObjectPicker';
import { OperationForm } from '../../components/console/OperationForm';
import { useConsoleQuery } from '../../components/console/useConsoleQuery';
import { useSession } from '../../app/session-context';
import {
  loadReturns, type DocumentLine, type ReturnOrderRow, type ReverseDocumentRow,
} from '../../api/console';

export function ReversePage() {
  const [tab, setTab] = useState('customer');
  const { scope } = useSession();
  usePageBusinessContext({ module: 'reverse', warehouseId: scope.warehouseId,
    ownerId: scope.ownerId });
  return (
    <Page
      title="逆向物流"
      breadcrumb={['仓储作业', '逆向']}
      description="客户退货必须对应真实发货；供应商退货与报废是审批后的负向过账；质检是守恒的状态转换。"
    >
      <Tabs
        activeKey={tab}
        onChange={setTab}
        items={[
          { key: 'customer', label: '客户退货', children: <CustomerReturns /> },
          { key: 'supplier', label: '供应商退货与报废', children: <ReverseDocuments /> },
          { key: 'quality', label: '质检处置', children: <QualityPanel /> },
        ]}
      />
    </Page>
  );
}

function CustomerReturns() {
  const { can } = useSession();
  const [search, setSearch] = useState('');
  const query = useConsoleQuery((token, filters) => loadReturns(token, filters), { pageSize: 25 });
  const data = query.rows as { returns?: { rows: ReturnOrderRow[]; total: number } };
  const rows = data.returns?.rows ?? [];

  return (
    <DocumentWorkbench<ReturnOrderRow>
      title="客户退货单"
      description="退货收货进入待检（QUARANTINE），放行是独立的质量转换。"
      filters={(
        <Space>
          <Input.Search size="small" allowClear placeholder="退货单号 / 客户参考"
            style={{ width: 240 }} value={search}
            onChange={(event) => setSearch(event.target.value)}
            onSearch={(value) => query.apply({ search: value || undefined })} />
          <Button size="small" onClick={() => void query.reload()}>刷新</Button>
        </Space>
      )}
      rows={rows}
      total={data.returns?.total ?? 0}
      loading={query.loading}
      error={query.error}
      page={query.page}
      pageSize={query.pageSize}
      onPage={query.setPage}
      onPageSize={query.setPageSize}
      rowKey={(row) => row.id}
      empty="没有退货单"
      extra={can('return.write') ? <CreateReturn onDone={() => void query.reload()} /> : null}
      columns={[
        { title: '退货单号', dataIndex: 'order_no', width: 180 },
        { title: '状态', dataIndex: 'state', width: 120,
          render: (value: string) => <StatusTag state={value} /> },
        { title: '原发运', dataIndex: 'shipment_id', width: 100,
          render: (value: number | null) => value ?? '—' },
        { title: '客户参考', dataIndex: 'customer_ref', width: 140,
          render: (value: string | null) => value ?? '—' },
        { title: '预期', dataIndex: 'expected_by_uom', width: 140,
          render: (value: { uom: string; qty: string }[]) => value
            .map((item) => `${item.qty} ${item.uom}`).join(' · ') || '—' },
        { title: '已收', dataIndex: 'received_by_uom', width: 140,
          render: (value: { uom: string; qty: string }[]) => value
            .map((item) => `${item.qty} ${item.uom}`).join(' · ') || '—' },
      ]}
      detailTitle={(row) => `退货单 ${row.order_no}`}
      detail={(row) => <ReturnDetail row={row} onChanged={() => void query.reload()} />}
    />
  );
}

function CreateReturn({ onDone }: { onDone: () => void }) {
  const { scope } = useSession();
  return (
    <OperationForm
      capabilityId="CAP-RET-001"
      title="新建客户退货单"
      buttonLabel="新建退货单"
      buttonProps={{ type: 'primary', size: 'small' }}
      description="退货必须关联真实发运：没有发货记录就没有可退的货。"
      fields={[
        { name: 'order_no', label: '退货单号', rules: [{ required: true, message: '需要单号' }] },
        { name: 'owner_id', label: '货主', rules: [{ required: true, message: '选择货主' }],
          render: () => <ObjectPicker kind="owner" /> },
        { name: 'shipment_id', label: '原发运单', rules: [{ required: true, message: '需要发运单' }],
          help: '填写发运单编号；发货记录可在出库单详情中查看。' },
        { name: 'customer_ref', label: '客户参考（可选）' },
        { name: 'lines', label: '退货行', initialValue: [{ product_id: undefined, expected_qty: 1,
          uom: 'EA' }], help: '每行填写物料、预期数量与单位。' },
      ]}
      payload={(values) => ({
        order_no: values.order_no,
        owner_id: values.owner_id,
        warehouse_id: scope.warehouseId ?? undefined,
        shipment_id: Number(values.shipment_id),
        customer_ref: values.customer_ref || undefined,
        lines: ((values.lines as Record<string, unknown>[]) ?? []).map((line) => ({
          product_id: line.product_id,
          expected_qty: String(line.expected_qty),
          uom: line.uom || 'EA',
        })),
      })}
      onDone={onDone}
    />
  );
}

function ReturnDetail({ row, onChanged }: { row: ReturnOrderRow; onChanged: () => void }) {
  return (
    <>
      <StateFacts items={[
        { label: '退货状态', value: <StatusTag state={row.state} /> },
        { label: '原发运', value: row.shipment_id ?? '—' },
        { label: '顾客参考', value: row.customer_ref ?? '—' },
        { label: '预期', value: row.expected_by_uom.map((item) => `${item.qty} ${item.uom}`).join(' · ') },
        { label: '已收', value: row.received_by_uom.map((item) => `${item.qty} ${item.uom}`).join(' · ') },
        { label: '备注', value: row.note ?? '—' },
      ]} />
      <Table
        size="small"
        rowKey="line_no"
        pagination={false}
        dataSource={row.lines}
        columns={[
          { title: '#', dataIndex: 'line_no', width: 50 },
          { title: '物料', width: 180,
            render: (_: unknown, line: DocumentLine) => line.sku ?? line.product_id },
          { title: '预期', width: 110,
            render: (_: unknown, line) => <Quantity value={line.expected_qty} uom={line.uom} /> },
          { title: '已收', width: 110,
            render: (_: unknown, line) => <Quantity value={line.received_qty} uom={line.uom} /> },
          { title: '状态', dataIndex: 'state', width: 110,
            render: (value: string) => <StatusTag state={value} /> },
        ]}
      />
      <Space style={{ marginTop: 12 }} wrap>
        {row.state !== 'closed' && (
          <OperationForm
            capabilityId="CAP-RET-003"
            title={`退货收货 ${row.order_no}`}
            buttonLabel="退货收货"
            buttonProps={{ size: 'small', type: 'primary' }}
            base={{ return_order_id: row.id }}
            description="收货进入待检质量状态；放行是后续的质量决定。"
            fields={[
              { name: 'receipt_no', label: '收货单号',
                rules: [{ required: true, message: '需要收货单号' }] },
              { name: 'location_id', label: '收货库位',
                rules: [{ required: true, message: '选择库位' }],
                render: () => <ObjectPicker kind="location" /> },
              { name: 'lot_code', label: '批次（可选）' },
              { name: 'lines', label: '收货行', initialValue: [{ product_id: undefined, qty: 1,
                uom: 'EA' }] },
            ]}
            payload={(values) => ({
              receipt_no: values.receipt_no,
              location_id: values.location_id,
              lot_code: values.lot_code || undefined,
              lines: ((values.lines as Record<string, unknown>[]) ?? []).map((line) => ({
                product_id: line.product_id,
                qty: String(line.qty),
                uom: line.uom || 'EA',
              })),
            })}
            onDone={onChanged}
          />
        )}
      </Space>
    </>
  );
}

function ReverseDocuments() {
  const { can } = useSession();
  const [kind, setKind] = useState<'supplier_return' | 'scrap'>('scrap');
  const query = useConsoleQuery((token, filters) => loadReturns(token, filters), { pageSize: 25 });
  const data = query.rows as { reverse_documents?: { rows: ReverseDocumentRow[]; total: number } };
  const rows = (data.reverse_documents?.rows ?? []).filter((row) => row.kind === kind);

  return (
    <DocumentWorkbench<ReverseDocumentRow>
      title="供应商退货 / 报废"
      description="审批通过不等于已执行：负向过账必须显式提交并携带审批令牌。"
      filters={(
        <Space>
          <Space.Compact>
            <Button size="small" type={kind === 'scrap' ? 'primary' : 'default'}
              onClick={() => setKind('scrap')}>报废</Button>
            <Button size="small" type={kind === 'supplier_return' ? 'primary' : 'default'}
              onClick={() => setKind('supplier_return')}>供应商退货</Button>
          </Space.Compact>
          <Button size="small" onClick={() => void query.reload()}>刷新</Button>
        </Space>
      )}
      rows={rows}
      total={rows.length}
      loading={query.loading}
      error={query.error}
      page={0}
      pageSize={rows.length || 25}
      onPage={() => undefined}
      onPageSize={() => undefined}
      rowKey={(row) => row.id}
      empty={kind === 'scrap' ? '没有报废单' : '没有供应商退货单'}
      extra={can(kind === 'scrap' ? 'return.scrap' : 'return.supplier') ? (
        <OperationForm
          capabilityId={kind === 'scrap' ? 'CAP-RET-004' : 'CAP-RET-002'}
          title={kind === 'scrap' ? '创建报废单' : '创建供应商退货单'}
          buttonLabel={kind === 'scrap' ? '新建报废' : '新建退货'}
          buttonProps={{ type: 'primary', size: 'small' }}
          description="创建草稿；提交过账需要审批令牌（高风险过账）。"
          fields={[
            { name: 'doc_no', label: '单据号', rules: [{ required: true, message: '需要单号' }] },
            { name: 'reason', label: '原因', rules: [{ required: true, message: '需要原因' }] },
            { name: 'lines', label: '明细行', initialValue: [{ identity_id: '', qty: 1, uom: 'EA',
              location_id: '' }], help: '库存身份来自库存查询页；数量与单位必须一致。' },
          ]}
          payload={(values) => ({
            doc_no: values.doc_no,
            reason: values.reason,
            warehouse_id: undefined,
            post: false,
            lines: ((values.lines as Record<string, unknown>[]) ?? []).map((line) => ({
              identity_id: Number(line.identity_id),
              qty: String(line.qty),
              uom: line.uom || 'EA',
              location_id: line.location_id ? Number(line.location_id) : undefined,
            })),
          })}
          onDone={() => void query.reload()}
        />
      ) : null}
      columns={[
        { title: '单据号', dataIndex: 'doc_no', width: 180 },
        { title: '状态', dataIndex: 'state', width: 110,
          render: (value: string) => <StatusTag state={value} /> },
        { title: '原因', dataIndex: 'reason', width: 170,
          render: (value: string | null) => value ?? '—' },
        { title: '审批', dataIndex: 'approved_by', width: 130,
          render: (value: string | null) => value ?? '未批准' },
        { title: '数量', dataIndex: 'qty_by_uom', width: 150,
          render: (value: { uom: string; qty: string }[]) => value
            .map((item) => `${item.qty} ${item.uom}`).join(' · ') || '—' },
        { title: '过账时间', dataIndex: 'posted_at', width: 170,
          render: (value: string | null) => value?.replace('T', ' ').slice(0, 19) ?? '—' },
      ]}
      detailTitle={(row) => `${row.kind === 'scrap' ? '报废' : '供应商退货'} ${row.doc_no}`}
      detail={(row) => (
        <Space direction="vertical" style={{ width: '100%' }}>
          <StateFacts items={[
            { label: '单据状态', value: <StatusTag state={row.state} /> },
            { label: '类型', value: row.kind },
            { label: '审批人', value: row.approved_by ?? '—' },
            { label: '审批记录', value: row.approval_grant_id ?? '—' },
            { label: '来源', value: row.source_ref ?? '—' },
            { label: '过账', value: row.posted_at?.replace('T', ' ').slice(0, 19) },
          ]} />
          <Table
            size="small"
            rowKey="line_no"
            pagination={false}
            dataSource={row.lines}
            columns={[
              { title: '#', dataIndex: 'line_no', width: 50 },
              { title: '库存身份', dataIndex: 'identity_id', width: 110 },
              { title: '库位', dataIndex: 'location_id', width: 110 },
              { title: '数量', width: 110,
                render: (_: unknown, line) => <Quantity value={line.qty} uom={line.uom} /> },
              { title: '状态', dataIndex: 'state', width: 110,
                render: (value: string) => <StatusTag state={value} /> },
            ]}
          />
          <Alert
            type="info"
            showIcon
            message="过账需要审批令牌"
            description="请在审批中心完成批准后，使用「待确认提交」中的审批信息重试过账；本页面不会伪造批准。"
          />
        </Space>
      )}
    />
  );
}

function QualityPanel() {
  const query = useConsoleQuery((token, filters) => loadReturns(token, filters), { pageSize: 1 });
  const canQuality = useSession().can('return.quality');
  return (
    <Card size="small" title="质检处置（待检 → 可用 / 冻结）">
      <Typography.Paragraph type="secondary" style={{ fontSize: 12 }}>
        质量转换是守恒的身份转换：数量不变，质量状态改变，并留下转换记录。待检库存不显示为可用库存。
      </Typography.Paragraph>
      {canQuality ? (
        <OperationForm
          capabilityId="CAP-RET-005"
          title="质量决定"
          buttonLabel="质量决定"
          buttonProps={{ type: 'primary', size: 'small' }}
          description="批准会把待检库存转换为可用；拒绝保持隔离。此动作不改变在手数量。"
          fields={[
            { name: 'identity_id', label: '库存身份',
              rules: [{ required: true, message: '需要身份' }] },
            { name: 'location_id', label: '库位', rules: [{ required: true, message: '选择库位' }],
              render: () => <ObjectPicker kind="location" /> },
            { name: 'qty', label: '数量', rules: [{ required: true, message: '需要数量' }] },
            { name: 'approve', label: '结论', initialValue: 'true',
              render: () => (
                <select className="ant-input" defaultValue="true">
                  <option value="true">放行为可用</option>
                  <option value="false">维持隔离</option>
                </select>
              ) },
            { name: 'reason', label: '原因', rules: [{ required: true, message: '需要原因' }] },
          ]}
          payload={(values) => ({ ...values, approve: String(values.approve) === 'true',
            qty: String(values.qty) })}
          onDone={() => void query.reload()}
        />
      ) : (
        <Tag>当前账号没有质检权限（return.quality）</Tag>
      )}
    </Card>
  );
}
