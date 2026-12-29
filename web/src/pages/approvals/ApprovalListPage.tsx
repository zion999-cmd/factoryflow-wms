import { StrategyFacts } from '../strategy/StrategyOperation';
import { OperationForm } from '../../components/console/OperationForm';
import {operation} from './operation';
import { Alert, Button, Descriptions, Drawer, Input, Segmented, Space, Table, Tag, Typography, message } from 'antd';
import { useCallback, useEffect, useState } from 'react';
import { ShortEvidence, type Evidence } from '../inbound/ShortClose';
import { ReviewCenter } from './DocumentReview';
import { FlowProgress } from '../../components/console/FlowProgress';
import { Link, useParams } from 'react-router-dom';
import { useSession } from '../../app/session-context';
import { decideApproval, getApproval, listApprovals, revokeApproval } from '../../api/client';
import type { ApprovalDetail, ApprovalSummary } from '../../api/types';
import { describeError } from '../../api/errors';
import { Page } from '../../components/Page';
import { StatusTag } from '../../components/StatusTag';
import { EmptyState } from '../../components/EmptyState';
import { JsonBlock } from '../../components/JsonBlock';

import { OpeningFacts } from '../config/Opening';
import { KitFacts } from '../inventory/Kitting';

type View = 'pending' | 'mine' | 'all';

export function ApprovalListPage() {
  const { token, can, session } = useSession();
  const [page,setPage]=useState(1);
  const [total,setTotal]=useState(0);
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
      const data = await listApprovals(token, { view, limit: 20,offset:20*(page-1) });
      setTotal(data.total);
      if(!data.approvals.length&&page>1)setPage(Math.max(1,Math.ceil(data.total/20)));
      setRows(data.approvals);
    } catch (cause) {
      setError(describeError(cause));
      setRows([]);
    } finally {
      setLoading(false);
    }
  }, [token, view,page]);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    const handler = () => void load();
    window.addEventListener('ffwms:reload', handler);
    return () => window.removeEventListener('ffwms:reload', handler);
  }, [load]);

  const {approvalId: initialId} = useParams();
  const open = useCallback(async (approvalId: string) => {
    setNote('');
    if (!token) return;
    try {
      setDetail(await getApproval(token, approvalId));
    } catch (cause) {
      message.error(describeError(cause));
    }
  }, [token]);

  useEffect(() => { if (initialId) void open(initialId); }, [initialId,open]);

  /**
   * Re-read the object after a decision attempt.
   *
   * The approval REST endpoints have no `command_ref` query contract, so "did my decision land?"
   * is answered by the object's real state - not by inventing a command lookup that the server
   * does not offer, and not by claiming success we did not observe.
   */
  async function resync(approvalId: string, okText: string) {
    if (!token) return;
    const fresh = await getApproval(token, approvalId);
    setDetail(fresh);
    await load();
    message.success(okText);
  }

  async function decide(approve: boolean, sendBack=false) {
    if (!token || !detail) return;
    const approvalId = detail.approval_id;
    try {
      const result = await decideApproval(token, approvalId, approve, note.trim() || undefined, detail.flow?.version,sendBack);
      setNote('');
      await resync(approvalId, result.status==='requested' ? '本次意见已记录，等待其他岗位' : sendBack ? '已退回申请' : approve ? '已批准' : '已拒绝');
    } catch (cause) {
      message.error(describeError(cause));
      // Even a network failure leaves the object readable: show what the server actually says.
      try {
        setDetail(await getApproval(token, approvalId));
        await load();
      } catch {
        /* the list stays as it was; the next refresh re-reads the facts */
      }
    }
  }

  async function revoke() {
    if (!token || !detail) return;
    const approvalId = detail.approval_id;
    try {
      await revokeApproval(token, approvalId);
      await resync(approvalId, '已撤销');
    } catch (cause) {
      message.error(describeError(cause));
      try {
        setDetail(await getApproval(token, approvalId));
        await load();
      } catch {
        /* unchanged: the approval still shows its previously read state */
      }
    }
  }

  const canDecide = can('approval.decide');

  return (
    <Page title="审批中心" breadcrumb={['审批中心']}
      description="审批依据、审批决定与执行结果均以系统记录为准。"
      extra={<Space><ReviewCenter /><Button onClick={() => void load()}>刷新</Button></Space>}>
      {!canDecide && (
        <Alert type="info" showIcon style={{ marginBottom: 12 }}
          message="当前账号可以查看本人申请，不能审批他人请求。" />
      )}
      {session?.global_scope && can('config.manage') && <Link to="/config/flows">配置企业流程</Link>}
      <div className="ffwms-toolbar">
        <Segmented<View>
          value={view}
          onChange={(value) => {setPage(1);setView(value);}}
          options={[
            { label: '待处理', value: 'pending' },
            { label: '我提交的', value: 'mine' },
            { label: '全部可见', value: 'all' },
          ]}
        />
        <Tag>{total} 条（仅统计你可见的）</Tag>
      </div>
      {error && <Alert type="error" showIcon message={error} style={{ marginBottom: 12 }} />}
      <Table size="small" rowKey="approval_id" loading={loading} dataSource={rows}
        pagination={{ total,current:page,onChange:setPage,pageSize:20,showSizeChanger:false,hideOnSinglePage:true }}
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
          { title: '业务操作', dataIndex: 'capability_id',
            render: (_, row) => operation(row) },
          { title: '状态', render: (_, row) => <><StatusTag state={row.status} />
            {row.flow_step&&<div>
              {row.flow_step.overdue&&<Tag color="red">已超时</Tag>}
              {row.flow_step.state==='returned'?'退回修改':row.flow_step.title}
              {row.flow_step.pending.map(p=><div key={p.index}>{p.role} {p.person}
                {row.flow_step?.overdue&&p.backup&&' · 可接管 '+p.backup}</div>)}
            </div>}
          </> },
          {
            title: '可执行',
            render: (_, row) => (row.executable ? <Tag color="green">是</Tag> : <Tag>否</Tag>),
          },
          { title: '申请人', dataIndex: 'requested_by' },
          {
            title: '业务范围',
            render: (_, row) => (
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                {row.task_review
                  ? row.task_review.warehouses.join('、') || '待核对'
                  : <>仓 {row.warehouse_id ?? '—'} / 货主 {row.owner_id ?? '—'}</>}
              </Typography.Text>
            ),
          },
        ]}
      />
      <Drawer open={detail !== null} width={620} onClose={() => setDetail(null)} title="审批详情"
        destroyOnClose>
        {detail && (
          <Space direction="vertical" size={16} style={{ width: '100%' }}>
            <FlowProgress flow={detail.flow} />
            <Descriptions size="small" column={1} bordered>
              <Descriptions.Item label="审批号">{detail.approval_id}</Descriptions.Item>
              <Descriptions.Item label="业务操作">{operation(detail)}</Descriptions.Item>
              <Descriptions.Item label="状态"><StatusTag state={detail.status} /></Descriptions.Item>
              <Descriptions.Item label="申请人">{detail.requested_by}</Descriptions.Item>
              <Descriptions.Item label="审批人">{detail.decided_by ?? '—'}</Descriptions.Item>
              <Descriptions.Item label="执行人">{detail.approved_for ?? '—'}</Descriptions.Item>
              <Descriptions.Item label="可执行">{detail.executable ? '是' : '否'}</Descriptions.Item>
              <Descriptions.Item label="已核销">{detail.consumed_at ?? '否'}</Descriptions.Item>
            </Descriptions>
            <div>
              <Typography.Title level={5}>审批依据</Typography.Title>
              {detail.task_review ? <>
                <Descriptions size="small" column={1} bordered>
                  <Descriptions.Item label="任务单号">{detail.task_review.task_no ?? '待核对'}</Descriptions.Item>
                  <Descriptions.Item label="申请证明仓库">{detail.task_review.warehouses.join('、') || '待核对'}</Descriptions.Item>
                  {detail.task_review.action === 'restore_loss'
                    ? <Descriptions.Item label="找回入库">{detail.task_review.restore_location ?? '库位待核实'} · {detail.task_review.restore_qty}</Descriptions.Item>
                    : detail.task_review.quantities.length > 0 && <Descriptions.Item label="涉及数量">
                      {detail.task_review.quantities.map(q => q.qty + ' ' + q.uom).join('、')}
                    </Descriptions.Item>}
                  <Descriptions.Item label="原因">{String(detail.subject?.reason ?? '未登记')}</Descriptions.Item>
                </Descriptions>
                {!detail.task_review.covered && ['requested', 'approved'].includes(detail.status)
                  && <Alert type="warning" showIcon message="原申请与任务仓库或当前在途实绩不符。请撤销或驳回，核实后重新申请。" />}
              </> : detail.strategy_impact
                ? <StrategyFacts impact={detail.strategy_impact}/>
                : detail.capability_id === 'CAP-IN-012' && detail.subject
                ? <ShortEvidence facts={detail.subject as unknown as Evidence} />
                : detail.capability_id === 'CAP-OPEN-002' && detail.subject
                ? <OpeningFacts facts={detail.subject} />
                : detail.capability_id === 'CAP-KIT-002' && detail.subject
                ? <KitFacts facts={detail.subject} />
                : <JsonBlock value={detail.subject ?? {}} />}
            </div>
            {['requested', 'approved'].includes(detail.status) && (canDecide||detail.requested_by===session?.principal_id||detail.decided_by===session?.principal_id) && (
              <Space direction="vertical" style={{ width: '100%' }}>
                {detail.status==='requested'&&canDecide&&detail.requested_by!==session?.principal_id&&<Input.TextArea rows={2} maxLength={200} placeholder={detail.flow?'填写本步处理意见':'审批意见（可选）'} value={note}
                  onChange={(event) => setNote(event.target.value)} />}
                <Space>
                  {detail.status === 'requested' && canDecide && detail.requested_by!==session?.principal_id && <>
                    <Button type="primary" disabled={detail.task_review?.covered === false || (!!detail.flow && !note.trim())} onClick={() => void decide(true)}>批准</Button>
                    <Button danger disabled={!!detail.flow && !note.trim()} onClick={() => void decide(false)}>拒绝</Button>
                    {detail.flow && <Button disabled={!note.trim()} onClick={()=>void decide(false,true)}>退回修改</Button>}
                  </>}
                  {(detail.requested_by===session?.principal_id||detail.decided_by===session?.principal_id)&&
                    <Button onClick={() => void revoke()}>撤销</Button>}
                </Space>
              </Space>
            )}
            {detail.strategy_impact ? <>
              {detail.subject && detail.executable && detail.status==='approved'
                && detail.approved_for===session?.principal_id && can('strategy.manage') && can('stock.read') &&
                <OperationForm key={detail.approval_id} title="正式发布仓储策略" buttonLabel="按原审批发布"
                  capabilityId="CAP-RES-015" base={detail.subject} fields={[]} approvalToken={detail.approval_id}
                  description={<StrategyFacts impact={detail.strategy_impact}/>}
                  onDone={()=>void resync(detail.approval_id,'已回读策略审批状态')}/>}
              <Link to="/strategy">返回策略与优化</Link>
            </> : detail.capability_id === 'CAP-OPEN-002'
              ? <Link to="/config/onboarding">返回初始化向导核实期初</Link>
              : detail.task_review
              ? <Link to={detail.capability_id === 'CAP-MV-002' ? '/operations' : '/tasks?search=' + encodeURIComponent(detail.task_review.task_no ?? '')}>返回原作业核实</Link>
              : <Link to="/approvals/execute">去执行高风险业务（冻结/报废）</Link>}
          </Space>
        )}
      </Drawer>
    </Page>
  );
}
