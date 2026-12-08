import { Alert, Button, Card, Descriptions, Form, Input, InputNumber, Select, Space, Steps, Table, Tag, Typography, message } from 'antd';
import { useCallback, useEffect, useState } from 'react';
import { useSession } from '../../app/session-context';
import { getApproval, requestApproval, listApprovals } from '../../api/client';
import { invokeRead } from '../../api/commands';
import { newCommandRef } from '../../api/commands';
import { useSubmission } from '../../api/submission';
import type { ApprovalSummary } from '../../api/types';
import { describeError } from '../../api/errors';
import { Page } from '../../components/Page';
import { Quantity } from '../../components/Quantity';
import { StatusTag } from '../../components/StatusTag';
import { EmptyState } from '../../components/EmptyState';

interface StockRow {
  identity_id: number;
  location_id: number;
  sku: string;
  product_name?: string;
  location_code: string;
  uom: string;
  on_hand: string;
  quality_status?: string;
}

/**
 * One real high-risk business, end to end: scrap (CAP-RET-004).
 *
 * The page never fabricates the outcome. Requesting creates a server-side approval bound to
 * the facts; deciding requires an independent principal; executing submits the *same* facts
 * plus the approval token, and the server re-verifies and consumes it in the business
 * transaction. If the network drops, the page looks the command up instead of retrying blind.
 */
export function ApprovalExecutePage() {
  const { token, scope, can } = useSession();
  const [stock, setStock] = useState<StockRow[]>([]);
  const [approvalId, setApprovalId] = useState<string | null>(null);
  const [pending, setPending] = useState<ApprovalSummary[]>([]);
  const [executed, setExecuted] = useState<{ commandRef: string; result: unknown } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [form] = Form.useForm();
  const submit = useSubmission();

  const loadStock = useCallback(async () => {
    if (!token || scope.warehouseId === null) return;
    const payload: Record<string, unknown> = { warehouse_id: scope.warehouseId, limit: 20 };
    if (scope.ownerId !== null) payload.owner_id = scope.ownerId;
    try {
      const response = await invokeRead<{ result: { stock: { sample: StockRow[] } } }>(
        token, 'CAP-RPT-001', payload);
      setStock(response.result.result.stock.sample);
    } catch (cause) {
      setError(describeError(cause));
    }
  }, [token, scope.warehouseId, scope.ownerId]);

  const loadApprovals = useCallback(async () => {
    if (!token) return;
    try {
      const data = await listApprovals(token, { capability_id: 'CAP-RET-004', view: 'mine' });
      setPending(data.approvals);
      const approved = data.approvals.find((row) => row.status === 'approved');
      if (approved) setApprovalId(approved.approval_id);
    } catch (cause) {
      setError(describeError(cause));
    }
  }, [token]);

  useEffect(() => {
    void loadStock();
    void loadApprovals();
  }, [loadStock, loadApprovals]);

  async function request(values: {
    identity_id: number;
    location_id: number;
    qty: string;
    reason: string;
  }) {
    if (!token || scope.warehouseId === null) return;
    setError(null);
    const payload = {
      doc_no: `SCR-${newCommandRef('d').slice(-10)}`,
      warehouse_id: scope.warehouseId,
      reason: values.reason,
      lines: [{
        identity_id: values.identity_id,
        location_id: values.location_id,
        qty: String(values.qty),
      }],
    };
    try {
      const created = await requestApproval(token, 'CAP-RET-004', payload);
      setApprovalId(created.approval_id);
      message.success('审批已提交，等待独立审批人处理');
      await loadApprovals();
    } catch (cause) {
      setError(describeError(cause));
    }
  }

  async function execute() {
    if (!token || !approvalId || scope.warehouseId === null) return;
    setError(null);
    const detail = await getApproval(token, approvalId).catch(() => null);
    if (!detail) {
      setError('审批不可读');
      return;
    }
    const facts = (detail.subject ?? {}) as { lines?: { identity_id: number; location_id: number; qty: string }[]; doc_no?: string; reason?: string };
    if (!facts.lines || facts.lines.length === 0 || !facts.doc_no) {
      setError('审批缺少可执行事实（subject 为空），拒绝盲目执行');
      return;
    }
    setError(null);
    const outcome = await submit.write('CAP-RET-004', {
        doc_no: facts.doc_no,
        warehouse_id: scope.warehouseId,
        reason: facts.reason ?? 'approved scrap',
      lines: facts.lines.map((line) => ({
        identity_id: line.identity_id,
        location_id: line.location_id,
        qty: line.qty,
      })),
    }, { approvalToken: approvalId });

    if (outcome.kind === 'unknown') {
      // The reference is kept; ask the server what happened before touching the facts locally.
      const settled = await submit.reconcile(outcome.record.commandRef);
      setError(settled
        ? '网络中断：已从服务器恢复该命令的真实结果，未产生重复业务事实。'
        : '网络中断且服务器尚无该命令：可用同一 command_ref 重试（服务端幂等）。');
      return;
    }
    if (outcome.kind === 'duplicate') return;
    if (outcome.kind === 'refused') {
      setError(describeError(outcome.error));
      return;
    }
    setExecuted({ commandRef: outcome.record.commandRef, result: outcome.record.result ?? {} });
    message.success('执行完成：库存已按审批事实过账');
    await loadStock();
    await loadApprovals();
  }

  if (!can('return.scrap')) {
    return (
      <Page title="审批执行（报废）">
        <Alert type="warning" showIcon message="当前账号没有 return.scrap 权限，不能发起或执行报废。" />
      </Page>
    );
  }

  return (
    <Page title="审批执行 · 报废" breadcrumb={['审批中心', '报废执行']}
      description="申请人 → 独立审批人 → 执行 → 核销 → 审计，全部发生在服务端。页面只负责提交事实与展示结果。">
      <Steps
        size="small"
        current={executed ? 3 : approvalId ? 2 : 0}
        items={[{ title: '申请' }, { title: '独立审批' }, { title: '执行' }, { title: '核销/审计' }]}
        style={{ marginBottom: 16 }}
      />
      {error && <Alert type="error" showIcon message={error} style={{ marginBottom: 12 }} />}

      <Space direction="vertical" size={16} style={{ width: '100%' }}>
        <Card variant="outlined" title="① 选择真实库存并发起申请">
          <Table size="small" rowKey={(row) => `${row.identity_id}-${row.location_id}`}
            dataSource={stock} pagination={false}
            locale={{ emptyText: <EmptyState text="当前作用域没有可报废的库存" /> }}
            columns={[
              { title: '物料', render: (_, row) => `${row.sku} ${row.product_name ?? ''}` },
              { title: '库位', dataIndex: 'location_code' },
              { title: '质量', render: (_, row) => <StatusTag state={row.quality_status} /> },
              { title: '现有', render: (_, row) => <Quantity value={row.on_hand} uom={row.uom} /> },
            ]}
          />
          <Form
            form={form}
            layout="inline"
            style={{ marginTop: 16, gap: 8, flexWrap: 'wrap' }}
            onFinish={(values) =>
              void request(values as {
                identity_id: number;
                location_id: number;
                qty: string;
                reason: string;
              })
            }
          >
            <Form.Item name="identity_id" rules={[{ required: true, message: '选择库存' }]}>
              <Select
                style={{ width: 320 }}
                placeholder="选择一条库存"
                showSearch
                optionFilterProp="label"
                options={stock.map((row) => ({
                  value: row.identity_id,
                  label: `${row.sku} @ ${row.location_code}（${row.on_hand} ${row.uom}）`,
                }))}
                onChange={(value: number) => {
                  const row = stock.find((item) => item.identity_id === value);
                  if (row) {
                    form.setFieldsValue({
                      identity_id: row.identity_id,
                      location_id: row.location_id,
                      qty: row.on_hand,
                    });
                  }
                }}
              />
            </Form.Item>
            <Form.Item name="location_id" rules={[{ required: true, message: '库位' }]}>
              <InputNumber placeholder="库位 ID" style={{ width: 120 }} />
            </Form.Item>
            <Form.Item name="qty" rules={[{ required: true, message: '数量' }]}>
              <Input placeholder="数量" style={{ width: 100 }} />
            </Form.Item>
            <Form.Item name="reason" rules={[{ required: true, min: 3, message: '原因至少 3 字' }]}>
              <Input placeholder="报废原因" style={{ width: 220 }} />
            </Form.Item>
            <Form.Item>
              <Button type="primary" htmlType="submit">提交审批</Button>
            </Form.Item>
          </Form>
        </Card>

        <Card variant="outlined" title="② 独立审批后执行（同一人不能既申请又审批）">
          {approvalId ? (
            <Space direction="vertical" style={{ width: '100%' }}>
              <Descriptions size="small" column={2}>
                <Descriptions.Item label="审批号">{approvalId}</Descriptions.Item>
                <Descriptions.Item label="状态（服务端）">
                  <ApprovalStatusLine token={token} approvalId={approvalId} />
                </Descriptions.Item>
              </Descriptions>
              <Button type="primary" onClick={() => void execute()}>批准后执行</Button>
            </Space>
          ) : (
            <Typography.Text type="secondary">尚无审批：先提交申请，再由另一个账号批准。</Typography.Text>
          )}
        </Card>

        <Card variant="outlined" title="③ 执行结果与命令事实">
          {executed ? (
            <Space direction="vertical" style={{ width: '100%' }}>
              <Tag>command_ref：{executed.commandRef}</Tag>
              <pre style={{ background: '#fafafa', padding: 12, borderRadius: 6, fontSize: 12 }}>
                {JSON.stringify(executed.result, null, 2)}
              </pre>
            </Space>
          ) : (
            <Typography.Text type="secondary">执行后在此展示服务端返回的真实结果。</Typography.Text>
          )}
        </Card>

        <Card variant="outlined" title="我提交的报废申请（服务端事实）">
          {pending.length === 0 ? (
            <EmptyState text="还没有提交过报废申请" />
          ) : (
            pending.map((row) => (
              <div key={row.approval_id} style={{ display: 'flex', justifyContent: 'space-between' }}>
                <Typography.Text>{row.approval_id.slice(0, 8)}…</Typography.Text>
                <StatusTag state={row.status} />
              </div>
            ))
          )}
        </Card>
      </Space>
    </Page>
  );
}

function ApprovalStatusLine({ token, approvalId }: { token: string | null; approvalId: string }) {
  const [status, setStatus] = useState<string>('…');
  useEffect(() => {
    void (async () => {
      try {
        const detail = await getApproval(token, approvalId);
        setStatus(detail.status);
      } catch {
        setStatus('不可读');
      }
    })();
  }, [token, approvalId]);
  return <StatusTag state={status} />;
}
