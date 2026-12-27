import { useSearchParams } from 'react-router-dom';
/**
 * Reverse logistics console (P0006.3 §10).
 *
 * Three flows that must not be merged: a customer return comes **from a real shipment**, a supplier
 * return and a scrap are **authorised postings** (approval first, posting second), and a quality
 * decision is a conserving status conversion. Quarantined stock is shown as quarantined.
 */
import { Alert, Button, Card, Form, Input, InputNumber, Modal, Space, Table, Tabs, Tag, Typography } from 'antd';
import { Execution, NewReturn } from './Execution';
import { useState } from 'react';
import { Page } from '../../components/Page';
import { usePageBusinessContext } from '../../copilot/page-context';
import { StatusTag } from '../../components/StatusTag';
import { Quantity } from '../../components/Quantity';
import { DocumentWorkbench, StateFacts } from '../../components/console/DocumentWorkbench';
import { ObjectPicker } from '../../components/console/ObjectPicker';
import { IdentityPicker } from '../../components/console/IdentityPicker';
import { OperationForm } from '../../components/console/OperationForm';
import { ApprovalAction } from '../../components/console/ApprovalAction';
import { useSubmission } from '../../api/submission';
import { useConsoleQuery } from '../../components/console/useConsoleQuery';
import { useSession } from '../../app/session-context';
import {
  loadReturns, type ReturnOrderRow, type ReverseDocumentRow,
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
  const [params] = useSearchParams();
  const [search, setSearch] = useState(params.get('search') ?? '');
  const query = useConsoleQuery((token, filters) => loadReturns(token, filters), { initial: {search:search||undefined}, pageSize: 25 });
  const data = query.rows as { returns?: { rows: ReturnOrderRow[]; total: number } };
  const rows = data.returns?.rows ?? [];

  return (
    <DocumentWorkbench<ReturnOrderRow>
      title="客户退货单"
      description="退货收货后进入待检状态，放行是独立的质量处置。"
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
      extra={can('return.write') ? <NewReturn onDone={() => void query.reload()} /> : null}
      columns={[
        { title: '退货单号', dataIndex: 'order_no', width: 180 },
        { title: '状态', dataIndex: 'state', width: 120,
          render: (value: string) => <StatusTag state={value} /> },
        { title: '原发运', dataIndex: 'shipment_no', width: 100,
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
      detail={(row) => <Execution key={row.id} id={row.id} changed={() => void query.reload()} />}
    />
  );
}

function ReverseDocuments() {
  const { can } = useSession();
  const [kind, setKind] = useState<'supplier_return' | 'scrap'>('scrap');
  const query = useConsoleQuery((token, filters) => loadReturns(token, filters), { pageSize: 25, initial: { kind: 'scrap' } });
  const data = query.rows as { reverse_documents?: { rows: ReverseDocumentRow[]; total: number } };
  const rows = data.reverse_documents?.rows ?? [];

  return (
    <DocumentWorkbench<ReverseDocumentRow>
      title="供应商退货 / 报废"
      description="退供获批后须预占、拣货并确认交接，实际发运时扣账。报废须独立审批。"
      filters={(
        <Space>
          <Space.Compact>
            <Button size="small" type={kind === 'scrap' ? 'primary' : 'default'}
              onClick={() => { setKind('scrap'); query.apply({ kind: 'scrap' }); }}>报废</Button>
            <Button size="small" type={kind === 'supplier_return' ? 'primary' : 'default'}
              onClick={() => { setKind('supplier_return'); query.apply({ kind: 'supplier_return' }); }}>供应商退货</Button>
          </Space.Compact>
          <Button size="small" onClick={() => void query.reload()}>刷新</Button>
        </Space>
      )}
      rows={rows}
      total={data.reverse_documents?.total ?? 0}
      loading={query.loading}
      error={query.error}
      page={query.page}
      pageSize={query.pageSize}
      onPage={query.setPage}
      onPageSize={query.setPageSize}
      rowKey={(row) => row.id}
      empty={kind === 'scrap' ? '没有报废单' : '没有供应商退货单'}
      extra={can(kind === 'scrap' ? 'return.scrap' : 'return.supplier') ? (
        kind === 'supplier_return' ? <NewReturn supplier onDone={() => void query.reload()} /> :
        <ScrapOrderForm onDone={() => void query.reload()} />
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
      detail={(row) => row.kind === 'supplier_return' ?
        <Execution key={row.id} id={row.id} supplier changed={() => void query.reload()} /> : (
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
          <ReversePosting doc={row} onChanged={() => window.dispatchEvent(new Event('ffwms:reload'))} />
        </Space>
      )}
    />
  );
}

/** Reverse-document lines: real stock identities, no typed database ids.
 *
 * The location and unit come from the selected stock row: asking the operator to name them again
 * would let the line disagree with the balance it scrapes.
 */
function ReverseLines({ form }: { form: import('antd').FormInstance }) {
  const { scope } = useSession();
  return (
    <Form.List name="lines">
      {(fields, { add, remove }) => (
        <Space direction="vertical" style={{ width: '100%' }} size={6}>
          {fields.map((field) => (
            <Space key={field.key} wrap align="baseline">
              <Form.Item name={[field.name, 'identity_id']}
                rules={[{ required: true, message: '选择库存' }]} noStyle>
                <IdentityPicker warehouseId={scope.warehouseId} ownerId={scope.ownerId}
                  placeholder="库存身份"
                  onChange={(_id, row) => {
                    form.setFieldValue(['lines', field.name, 'location_id'], row?.location_id);
                    form.setFieldValue(['lines', field.name, 'uom'], row?.uom);
                  }} />
              </Form.Item>
              <Form.Item name={[field.name, 'location_id']} noStyle>
                <Input type="hidden" />
              </Form.Item>
              <Form.Item name={[field.name, 'qty']}
                rules={[{ required: true, message: '数量' }]} noStyle>
                <InputNumber min={0.0001} placeholder="数量" style={{ width: 110 }} />
              </Form.Item>
              <Button size="small" danger type="link" onClick={() => remove(field.name)}>
                删除
              </Button>
            </Space>
          ))}
          <Button size="small" onClick={() => add({ qty: 1, uom: 'EA' })}>增加一行</Button>
        </Space>
      )}
    </Form.List>
  );
}

/**
 * Creating a scrap / supplier-return document **is** a high-risk operation: the capability refuses
 * to create even a draft without an approval, so the screen collects the content, asks for an
 * independent approval and only then executes. The document exists after execution.
 */
function ScrapOrderForm({ onDone }: { onDone: () => void }) {
  const { scope } = useSession();
  const { write } = useSubmission();
  const [form] = Form.useForm();
  const [open, setOpen] = useState(false);
  const [payload, setPayload] = useState<Record<string, unknown> | null>(null);
  const build = async () => {
    const values = await form.validateFields();
    setPayload({
      doc_no: values.doc_no,
      reason: values.reason,
      warehouse_id: scope.warehouseId ?? undefined,
      post: true,
      lines: ((values.lines as Record<string, unknown>[]) ?? []).map((line) => ({
        identity_id: Number(line.identity_id),
        location_id: Number(line.location_id),
        qty: String(line.qty),
      })),
    });
  };
  return (
    <>
      <Button size="small" type="primary" onClick={() => setOpen(true)}>
        新建报废
      </Button>
      <Modal open={open} width={760} footer={null} destroyOnClose
        title="报废（需独立审批）"
        onCancel={() => setOpen(false)}>
        <Form form={form} layout="vertical" size="small"
          initialValues={{ lines: [{ qty: 1 }] }}>
          <Form.Item name="doc_no" label="单据号" rules={[{ required: true, message: '需要单号' }]}>
            <Input />
          </Form.Item>
          <Form.Item name="reason" label="原因" rules={[{ required: true, message: '需要原因' }]}>
            <Input />
          </Form.Item>
          <Form.Item name="lines" label="明细行"
            help="从真实库存中选择；库位与单位随库存带出，库存身份即业务对象。">
            <ReverseLines form={form} />
          </Form.Item>
        </Form>
        <Space direction="vertical" style={{ width: '100%' }} size={8}>
          <Button size="small" onClick={() => void build()}>生成申请内容</Button>
          <ApprovalAction
            capabilityId={'CAP-RET-004'}
            payload={payload}
            label="申请报废审批"
            executeLabel="批准后报废过账"
            description="审批绑定单号、动作与内容摘要；批准后在本页直接执行，不需要复制审批号。"
            onExecute={async (approvalToken, approved) => {
              const outcome = await write('CAP-RET-004', approved,
                { approvalToken });
              if (outcome.kind === 'done') {
                setOpen(false);
                setPayload(null);
                onDone();
              }
            }}
          />
        </Space>
      </Modal>
    </>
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
              rules: [{ required: true, message: '需要身份' }],
              render: () => <IdentityPicker qualityStatus={['QUARANTINE', 'BLOCKED']} /> },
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
        <Tag>当前账号没有质检权限</Tag>
      )}
    </Card>
  );
}

/** Posting a supplier return / scrap: a high-risk write that needs an independent approval. */
function ReversePosting({ doc, onChanged }: { doc: ReverseDocumentRow; onChanged: () => void }) {
  const { write } = useSubmission();
  const capabilityId = doc.kind === 'scrap' ? 'CAP-RET-004' : 'CAP-RET-002';
  const payload = {
    doc_no: doc.doc_no,
    reason: doc.reason ?? 'reverse document',
    warehouse_id: doc.warehouse_id,
    post: true,
    // The document's lines carry identity + location + qty; the unit belongs to the identity.
    lines: doc.lines.map((line) => ({
      identity_id: line.identity_id,
      location_id: line.location_id as number,
      qty: line.qty,
    })),
  };
  if (doc.state === 'posted') {
    return (
      <Alert type="success" showIcon message="已过账"
        description={`过账时间 ${doc.posted_at?.replace('T', ' ').slice(0, 19) ?? '—'}；库存负向流水与审批关联已留痕。`} />
    );
  }
  return (
    <ApprovalAction
      capabilityId={capabilityId}
      payload={payload}
      label={doc.kind === 'scrap' ? '申请报废审批' : '申请供应商退货审批'}
      executeLabel={doc.kind === 'scrap' ? '批准后报废过账' : '批准后退货过账'}
      description="审批绑定本单据的单号、动作与内容摘要：换了内容就要重新申请。执行与核销在同一事务内完成。"
      onExecute={async (approvalToken, approved) => {
        const outcome = await write(capabilityId, approved, { approvalToken });
        if (outcome.kind === 'done') onChanged();
      }}
    />
  );
}
