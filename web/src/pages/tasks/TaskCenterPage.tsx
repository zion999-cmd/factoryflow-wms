/**
 * Unified task centre (P0006.3 §11).
 *
 * One queue for every task kind, because an operator does not care which document created the work.
 * The screen is deliberately explicit that **confirmation and posting are different facts**: a
 * confirmed line still shows its posted quantity as zero until the posting happened, and a stalled
 * task triggers a *diagnosis*, never an automatic "arrived" or "lost".
 */
import { Alert, Button, Card, Input, Space, Table, Tag, Typography } from 'antd';
import { useEffect, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { Page } from '../../components/Page';
import { usePageBusinessContext } from '../../copilot/page-context';
import { StatusTag, kindLabel, stateLabel } from '../../components/StatusTag';
import { OperationForm } from '../../components/console/OperationForm';
import { useConsoleQuery } from '../../components/console/useConsoleQuery';
import { loadTasks, type TaskRow } from '../../api/console';
import { useSession } from '../../app/session-context';
import { TaskLines, TaskOperations } from '../inbound/PutawayPage';

const KINDS = ['production', 'putaway', 'pick', 'move', 'transfer', 'replenishment', 'removal', 'repack'];
// `task_service._TRANSITIONS` plus the pause/exception side states: the screen filters by the
// service's own vocabulary instead of inventing one.
const STATES = ['created', 'assigned', 'in_progress', 'paused', 'exception', 'confirmed',
  'partially_posted', 'posted', 'closed', 'cancelled', 'abandoned'];

export function TaskCenterPage() {
  const { scope } = useSession();
  const [row, setRow] = useState<TaskRow | null>(null);
  usePageBusinessContext({
    module: 'tasks',
    warehouseId: scope.warehouseId,
    ownerId: scope.ownerId,
    subject: row ? { kind: 'task', id: row.task_no, label: row.task_no,
      state: row.state } : undefined,
    exception: row && row.state === 'exception' ? row.note ?? '任务异常' : null,
  });
  const [state, setState] = useState<string[]>([]);
  const [kind, setKind] = useState<string[]>([]);
  const [search, setSearch] = useState('');
  const [openOnly, setOpenOnly] = useState(true);
  // Deep links: another screen can open the task centre on one task (`/tasks?search=TASK-NO`).
  const [params] = useSearchParams();
  const linkedSearch = params.get('search') ?? '';
  // A deep link names a specific task: hiding it because it is already posted would make the
  // link useless, so a search drops the "open only" default.
  const query = useConsoleQuery((token, filters) => loadTasks(token, filters), {
    initial: { open_only: linkedSearch ? undefined : true,
      search: linkedSearch || undefined }, pageSize: 25,
  });
  useEffect(() => {
    if (linkedSearch) {
      setSearch(linkedSearch);
      setOpenOnly(false);
      query.apply({ search: linkedSearch });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [linkedSearch]);
  const rows = (query.rows as { rows?: TaskRow[] }).rows ?? [];

  const apply = (next: { state?: string[]; kind?: string[]; search?: string;
    openOnly?: boolean }) => {
    const nextState = next.state ?? state;
    const nextKind = next.kind ?? kind;
    const nextSearch = next.search ?? search;
    const nextOpen = next.openOnly ?? openOnly;
    setState(nextState);
    setKind(nextKind);
    setSearch(nextSearch);
    setOpenOnly(nextOpen);
    query.apply({
      status: nextState.length ? nextState : undefined,
      kind: nextKind.length ? nextKind : undefined,
      search: nextSearch || undefined,
      open_only: nextOpen ? true : undefined,
    });
  };

  return (
    <Page
      title="任务中心"
      breadcrumb={['仓储作业', '任务中心']}
      description="任务确认只是现场事实；过账才移动库存。超时只触发诊断，不会自动判定到达或丢失。"
    >
      <Card size="small" title={`任务（${query.total}）`}
        extra={(
          <Space wrap>
            <Input.Search size="small" allowClear placeholder="任务号" style={{ width: 180 }}
              value={search} onChange={(event) => setSearch(event.target.value)}
              onSearch={(value) => apply({ search: value })} />
            <Button size="small" type={openOnly ? 'primary' : 'default'}
              onClick={() => apply({ openOnly: !openOnly })}>
              {openOnly ? '仅未完成' : '全部状态'}
            </Button>
            <Button size="small" onClick={() => void query.reload()}>刷新</Button>
          </Space>
        )}
      >
        <Space direction="vertical" size={6} style={{ width: '100%', marginBottom: 8 }}>
          <Space size={4} wrap>
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>类型：</Typography.Text>
            {KINDS.map((value) => (
              <Tag.CheckableTag key={value} checked={kind.includes(value)}
                onChange={(checked) => apply({
                  kind: checked ? [...kind, value] : kind.filter((item) => item !== value),
                })}>{kindLabel(value)}</Tag.CheckableTag>
            ))}
          </Space>
          <Space size={4} wrap>
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>状态：</Typography.Text>
            {STATES.map((value) => (
              <Tag.CheckableTag key={value} checked={state.includes(value)}
                onChange={(checked) => apply({
                  state: checked ? [...state, value] : state.filter((item) => item !== value),
                })}>{stateLabel(value)}</Tag.CheckableTag>
            ))}
          </Space>
        </Space>
        {query.error && <Alert type="error" showIcon message={query.error} />}
        <Table<TaskRow>
          size="small"
          rowKey="id"
          loading={query.loading}
          dataSource={rows}
          pagination={{
            current: query.page + 1,
            pageSize: query.pageSize,
            total: query.total,
            showSizeChanger: true,
            showTotal: (count) => `共 ${count} 条（已按筛选条件统计）`,
            onChange: (page, size) => (size !== query.pageSize
              ? query.setPageSize(size) : query.setPage(page - 1)),
          }}
          columns={[
            { title: '任务号', dataIndex: 'task_no', width: 180 },
            { title: '类型', dataIndex: 'kind', width: 100,
              render: (kind: string) => kind === 'production' ? kindLabel(kind) : kind },
            { title: '状态', dataIndex: 'state', width: 110,
              render: (value: string) => <StatusTag state={value} /> },
            { title: '优先级', dataIndex: 'priority', width: 80 },
            { title: '执行人', dataIndex: 'assigned_to', width: 120,
              render: (value: string | null) => value ?? '未分派' },
            { title: '设备', dataIndex: 'device', width: 100,
              render: (value: string | null) => value ?? '—' },
            { title: '来源', width: 150,
              render: (_: unknown, row) =>
                row.kind === 'production' ? '生产工单' : `${row.source_type ?? '—'}${row.source_id ? ` #${row.source_id}` : ''}` },
            { title: '行 / 已确认 / 已过账', width: 170,
              render: (_: unknown, row) =>
                `${row.line_count} / ${row.confirmed_lines} / ${row.posted_lines}` },
            { title: '创建', dataIndex: 'created_at', width: 170,
              render: (value: string | null) => value?.replace('T', ' ').slice(0, 19) ?? '—' },
          ]}
          expandable={{
            onExpand: (expanded, record) => setRow(expanded ? record : null),
            expandedRowRender: (row) => (
              <Space direction="vertical" style={{ width: '100%' }}>
                <TaskFacts row={row} />
                <TaskLines row={row} />
                {row.kind === 'production'
                  ? <Alert type="info" message="请到生产物流原工单核对备料任务、交接及消耗。" />
                  : <>
                <TaskOperations task={row} onChanged={() => void query.reload()} />
                <Space wrap>
                  <OperationForm
                    capabilityId="CAP-TASK-012"
                    title={`停滞诊断 ${row.task_no}`}
                    buttonLabel="停滞诊断"
                    buttonProps={{ size: 'small', type: 'link' }}
                    base={{ task_id: row.id }}
                    fields={[]}
                    description="诊断只读：给出停滞原因，不改变任务状态，也不判定库存丢失。"
                    onDone={() => void query.reload()}
                  />
                  <OperationForm
                    capabilityId="CAP-TASK-005"
                    title={`标记丢失 ${row.task_no}`}
                    buttonLabel="标记丢失（需审批）"
                    buttonProps={{ size: 'small', danger: true }}
                    base={{ task_id: row.id }}
                    description="高风险：已发出但未到达的库存进入丢失处置，需要审批令牌。"
                    fields={[{ name: 'note', label: '说明' }]}
                    payload={(values) => ({ action: 'mark_lost', ...values })}
                    onDone={() => void query.reload()}
                  />
                  <OperationForm
                    capabilityId="CAP-TASK-005"
                    title={`核销损失 ${row.task_no}`}
                    buttonLabel="核销损失"
                    buttonProps={{ size: 'small', danger: true }}
                    base={{ task_id: row.id }}
                    description="核销写负向流水并留痕；同一行不能重复核销。"
                    fields={[{ name: 'note', label: '说明' }]}
                    payload={(values) => ({ action: 'write_off_loss', ...values })}
                    onDone={() => void query.reload()}
                  />
                  <OperationForm
                    capabilityId="CAP-TASK-005"
                    title={`恢复损失 ${row.task_no}`}
                    buttonLabel="找回并恢复"
                    buttonProps={{ size: 'small' }}
                    base={{ task_id: row.id }}
                    description="恢复是新的补偿过账，与被核销的过账关联留痕。"
                    fields={[{ name: 'note', label: '说明' }]}
                    payload={(values) => ({ action: 'restore_loss', ...values })}
                    onDone={() => void query.reload()}
                  />
                </Space>
                  </>}
              </Space>
            ),
          }}
        />
      </Card>
    </Page>
  );
}

function TaskFacts({ row }: { row: TaskRow }) {
  const facts: [string, unknown][] = [
    ['任务状态', <StatusTag state={row.state} />],
    ['分派时间', row.assigned_at?.replace('T', ' ').slice(0, 19)],
    ['开始时间', row.started_at?.replace('T', ' ').slice(0, 19)],
    ['确认时间', row.confirmed_at?.replace('T', ' ').slice(0, 19)],
    ['过账时间', row.posted_at?.replace('T', ' ').slice(0, 19)],
    ['取消原因', row.cancel_reason],
  ];
  return (
    <Space wrap size={16} style={{ fontSize: 12 }}>
      {facts.map(([label, value]) => (
        <span key={label}>
          <Typography.Text type="secondary">{label}：</Typography.Text>
          {value === null || value === undefined || value === '' ? '—' : (value as React.ReactNode)}
        </span>
      ))}
    </Space>
  );
}
