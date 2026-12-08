import { Alert, Button, Descriptions, Drawer, Input, Segmented, Space, Table, Tag, Typography, message } from 'antd';
import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { useSession } from '../../app/session-context';
import { decideApproval, getApproval, listApprovals, revokeApproval } from '../../api/client';
import type { ApprovalDetail, ApprovalSummary } from '../../api/types';
import { describeError } from '../../api/errors';
import { Page } from '../../components/Page';
import { StatusTag } from '../../components/StatusTag';
import { EmptyState } from '../../components/EmptyState';
import { JsonBlock } from '../../components/JsonBlock';

type View = 'pending' | 'mine' | 'all';

export function ApprovalListPage() {
  const { token, can } = useSession();
  const [view, setView] = useState<View>('pending');
  const [rows, setRows] = useState<ApprovalSummary[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [detail, setDetail] = useState<ApprovalDetail | null>(null);
  const [note, setNote] = useState('');

  const load = useCallback(async () => {
    if (!token) return;
    setLoading(true);
    setError(null);
    try {
      const data = await listApprovals(token, { view, limit: 100 });
      setRows(data.approvals);
    } catch (cause) {
      setError(describeError(cause));
      setRows([]);
    } finally {
      setLoading(false);
    }
  }, [token, view]);

  useEffect(() => {
    void load();
  }, [load]);

  async function open(approvalId: string) {
    if (!token) return;
    try {
      setDetail(await getApproval(token, approvalId));
    } catch (cause) {
      message.error(describeError(cause));
    }
  }

  async function decide(approve: boolean) {
    if (!token || !detail) return;
    try {
      await decideApproval(token, detail.approval_id, approve, note || undefined);
      message.success(approve ? '已批准' : '已拒绝');
      setNote('');
      setDetail(await getApproval(token, detail.approval_id));
      await load();
    } catch (cause) {
      message.error(describeError(cause));
    }
  }

  async function revoke() {
    if (!token || !detail) return;
    try {
      await revokeApproval(token, detail.approval_id);
      message.success('已撤销');
      setDetail(await getApproval(token, detail.approval_id));
      await load();
    } catch (cause) {
      message.error(describeError(cause));
    }
  }

  const canDecide = can('approval.decide');

  return (
    <Page title="审批中心" breadcrumb={['审批中心']}
      description="审批依据、决定与执行状态全部来自服务端事实；页面不做任何本地模拟。"
      extra={<Button onClick={() => void load()}>刷新</Button>}>
      {!canDecide && (
        <Alert type="info" showIcon style={{ marginBottom: 12 }}
          message="当前账号没有 approval.decide 权限：可以查看自己的申请，但不能审批他人请求。" />
      )}
      <div className="ffwms-toolbar">
        <Segmented<View>
          value={view}
          onChange={(value) => setView(value)}
          options={[
            { label: '待处理', value: 'pending' },
            { label: '我提交的', value: 'mine' },
            { label: '全部可见', value: 'all' },
          ]}
        />
        <Tag>{rows.length} 条（服务端已按可见性过滤）</Tag>
      </div>
      {error && <Alert type="error" showIcon message={error} style={{ marginBottom: 12 }} />}
      <Table size="small" rowKey="approval_id" loading={loading} dataSource={rows}
        pagination={{ pageSize: 20, hideOnSinglePage: true }}
        locale={{ emptyText: <EmptyState text="没有符合条件的审批" /> }}
        columns={[
          {
            title: '审批号', dataIndex: 'approval_id', width: 150,
            render: (value: string) => (
              <Button type="link" size="small" style={{ padding: 0 }} onClick={() => void open(value)}>
                {value.slice(0, 8)}…
              </Button>
            ),
          },
          { title: '能力', dataIndex: 'capability_id' },
          { title: '状态', render: (_, row) => <StatusTag state={row.status} /> },
          {
            title: '可执行',
            render: (_, row) => (row.executable ? <Tag color="green">是</Tag> : <Tag>否</Tag>),
          },
          { title: '申请人', dataIndex: 'requested_by' },
          {
            title: '业务范围',
            render: (_, row) => (
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                仓 {row.warehouse_id ?? '—'} / 货主 {row.owner_id ?? '—'}
              </Typography.Text>
            ),
          },
        ]}
      />
      <Drawer open={detail !== null} width={620} onClose={() => setDetail(null)} title="审批详情"
        destroyOnClose>
        {detail && (
          <Space direction="vertical" size={16} style={{ width: '100%' }}>
            <Descriptions size="small" column={1} bordered>
              <Descriptions.Item label="审批号">{detail.approval_id}</Descriptions.Item>
              <Descriptions.Item label="能力">{detail.capability_id}</Descriptions.Item>
              <Descriptions.Item label="状态"><StatusTag state={detail.status} /></Descriptions.Item>
              <Descriptions.Item label="申请人">{detail.requested_by}</Descriptions.Item>
              <Descriptions.Item label="审批人">{detail.decided_by ?? '—'}</Descriptions.Item>
              <Descriptions.Item label="执行人">{detail.approved_for ?? '—'}</Descriptions.Item>
              <Descriptions.Item label="可执行">{detail.executable ? '是' : '否'}</Descriptions.Item>
              <Descriptions.Item label="已核销">{detail.consumed_at ?? '否'}</Descriptions.Item>
            </Descriptions>
            <div>
              <Typography.Title level={5}>审批依据（服务端签名的事实）</Typography.Title>
              <JsonBlock value={detail.subject ?? {}} />
            </div>
            {['requested', 'approved'].includes(detail.status) && canDecide && (
              <Space direction="vertical" style={{ width: '100%' }}>
                <Input.TextArea rows={2} placeholder="审批意见（可选）" value={note}
                  onChange={(event) => setNote(event.target.value)} />
                <Space>
                  <Button type="primary" onClick={() => void decide(true)}>批准</Button>
                  <Button danger onClick={() => void decide(false)}>拒绝</Button>
                  <Button onClick={() => void revoke()}>撤销</Button>
                </Space>
              </Space>
            )}
            <Link to="/approvals/execute">去执行高风险业务（冻结/报废）</Link>
          </Space>
        )}
      </Drawer>
    </Page>
  );
}
