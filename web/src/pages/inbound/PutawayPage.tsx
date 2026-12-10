/**
 * Putaway console (P0006.3 §5.3).
 *
 * Putaway is a *task*: the recommendation is advice, confirmation is a field fact, and posting is
 * what moves stock. The screen shows the suggested location and the actual location separately so
 * the two can never be confused, and a confirmed-but-unposted task looks exactly like one - because
 * that is the state in which a stock error is usually introduced.
 */
import { Alert, Button, Card, InputNumber, Space, Table, Tag, Typography } from 'antd';
import { useState } from 'react';
import { Page } from '../../components/Page';
import { usePageBusinessContext } from '../../copilot/page-context';
import { StatusTag } from '../../components/StatusTag';
import { Quantity } from '../../components/Quantity';
import { ObjectPicker } from '../../components/console/ObjectPicker';
import { OperationForm } from '../../components/console/OperationForm';
import { useCapabilityRead } from '../../components/console/useCapabilityRead';
import { useConsoleQuery } from '../../components/console/useConsoleQuery';
import { useSession } from '../../app/session-context';
import { loadInbound, loadTasks, type PutawayDemandRow, type TaskRow } from '../../api/console';

export function PutawayPage() {
  const { scope, can } = useSession();
  usePageBusinessContext({ module: 'putaway', warehouseId: scope.warehouseId,
    ownerId: scope.ownerId });
  const [selected, setSelected] = useState<PutawayDemandRow[]>([]);

  const queue = useConsoleQuery(
    (token, filters) => loadInbound(token, { ...filters, limit: 1 }),
    { pageSize: 1 },
  );
  const tasks = useConsoleQuery(
    (token, filters) => loadTasks(token, { ...filters, kind: ['putaway'] }),
    { pageSize: 25 },
  );
  const demands = (queue.rows as { demand_queue?: { rows: PutawayDemandRow[]; total: number } })
    .demand_queue;

  return (
    <Page
      title="上架作业"
      breadcrumb={['仓储作业', '上架']}
      description="推荐库位只是建议；确认是现场事实；过账才移动库存。三者分开显示。"
    >
      <Card size="small" title={`待上架需求${demands?.total ? `（${demands.total}）` : ''}`}
        extra={(
          <Space>
            {can('task.write') && (
              <OperationForm
                capabilityId="CAP-PA-004"
                title="从需求创建上架任务"
                buttonLabel="创建上架任务"
                buttonProps={{ type: 'primary', size: 'small',
                  disabled: selected.length === 0 }}
                base={{ demand_ids: selected.map((row) => row.id),
                  warehouse_id: scope.warehouseId ?? undefined }}
                fields={[]}
                description="一个需求只能被认领一次；被拒绝说明它已被其他任务占用。"
                onDone={() => {
                  setSelected([]);
                  void queue.reload();
                  void tasks.reload();
                }}
              />
            )}
            <Button size="small" onClick={() => void queue.reload()}>刷新</Button>
          </Space>
        )}
      >
        {queue.error && <Alert type="error" showIcon message={queue.error} />}
        <Table<PutawayDemandRow>
          size="small"
          rowKey="id"
          loading={queue.loading}
          dataSource={demands?.rows ?? []}
          pagination={false}
          rowSelection={{
            selectedRowKeys: selected.map((row) => row.id),
            onChange: (keys) => setSelected((demands?.rows ?? [])
              .filter((row) => keys.includes(row.id))),
          }}
          columns={[
            { title: '收货单', dataIndex: 'receipt_no', width: 170 },
            { title: '物料', width: 200,
              render: (_: unknown, row) => row.sku ?? row.product_id },
            { title: '货主', dataIndex: 'owner_code', width: 100 },
            { title: '质量', dataIndex: 'quality_status', width: 110,
              render: (value: string | null) => (
                value === 'QUARANTINE' ? <Tag color="gold">待检</Tag> : <Tag>{value ?? '—'}</Tag>
              ) },
            { title: '数量', width: 130,
              render: (_: unknown, row) => <Quantity value={row.qty} uom={row.uom} /> },
            { title: '容器', dataIndex: 'hu_id', width: 90,
              render: (value: number | null) => value ?? '散货' },
            { title: '当前库位', dataIndex: 'location_code', width: 150,
              render: (value: string | null) => value ?? '收货暂存' },
            { title: '状态', dataIndex: 'state', width: 100,
              render: (value: string) => <StatusTag state={value} /> },
          ]}
        />
        {selected.length > 0 && (
          <RecommendationPanel demands={selected} />
        )}
      </Card>

      <Card size="small" style={{ marginTop: 12 }} title="上架任务">
        <TaskTable query={tasks} />
      </Card>
    </Page>
  );
}

interface RecommendationRow {
  location_id: number;
  location_code: string;
  score?: string;
  reasons?: string[];
  reason?: string;
}

function RecommendationPanel({ demands }: { demands: PutawayDemandRow[] }) {
  const first = demands[0];
  const { data, error } = useCapabilityRead<{
    recommendations?: RecommendationRow[];
    candidates?: RecommendationRow[];
  }>(
    'CAP-RES-013',
    first ? {
      action: 'recommend',
      product_id: first.product_id,
      identity_id: first.identity_id,
      qty: first.qty,
      uom: first.uom,
    } : null,
  );
  if (error) {
    return (
      <Alert type="warning" showIcon style={{ marginTop: 8 }}
        message={`推荐查询失败：${error}`} description="推荐失败不影响手工选择合法库位。" />
    );
  }
  const rows = data?.recommendations ?? data?.candidates ?? [];
  return (
    <Card size="small" title="上架推荐（建议，不是执行）" style={{ marginTop: 8 }}>
      <Typography.Paragraph type="secondary" style={{ fontSize: 12 }}>
        推荐来自服务端策略（CAP-RES-013），评分与不可用原因由服务端给出；推荐不会自动创建任务。
      </Typography.Paragraph>
      <Table
        size="small"
        rowKey={(row) => String(row.location_id)}
        pagination={false}
        dataSource={rows}
        columns={[
          { title: '库位', dataIndex: 'location_code', width: 180 },
          { title: '评分', dataIndex: 'score', width: 100,
            render: (value?: string) => value ?? '—' },
          { title: '依据', dataIndex: 'reasons',
            render: (value: string[] | undefined) => (value ?? []).join('；') || '—' },
          { title: '不可用原因', dataIndex: 'reason',
            render: (value: string | undefined) => value ?? '—' },
        ]}
      />
    </Card>
  );
}

export function TaskTable({ query, kinds }: { query: ReturnType<typeof useConsoleQuery>;
  kinds?: string[] }) {
  const rows = (query.rows as { rows?: TaskRow[] }).rows ?? [];
  return (
    <Table<TaskRow>
      size="small"
      rowKey="id"
      loading={query.loading}
      dataSource={rows}
      pagination={{
        current: query.page + 1,
        pageSize: query.pageSize,
        total: query.total,
        showTotal: (count) => `共 ${count} 条`,
        onChange: (page) => query.setPage(page - 1),
      }}
      columns={[
        { title: '任务号', dataIndex: 'task_no', width: 180 },
        { title: '类型', dataIndex: 'kind', width: 100 },
        { title: '状态', dataIndex: 'state', width: 110,
          render: (value: string) => <StatusTag state={value} /> },
        { title: '执行人/设备', width: 140,
          render: (_: unknown, row) => row.assigned_to ?? row.device ?? '未分派' },
        { title: '行数', dataIndex: 'line_count', width: 70 },
        { title: '已确认行', dataIndex: 'confirmed_lines', width: 90 },
        { title: '已过账行', dataIndex: 'posted_lines', width: 90 },
        { title: '来源', width: 140,
          render: (_: unknown, row) => `${row.source_type ?? '—'} ${row.source_id ?? ''}` },
        { title: '创建', dataIndex: 'created_at', width: 170,
          render: (value: string | null) => value?.replace('T', ' ').slice(0, 19) ?? '—' },
        ...(kinds === undefined ? [] : []),
      ]}
      expandable={{
        expandedRowRender: (row) => (
          <Space direction="vertical" style={{ width: '100%' }}>
            <TaskLines row={row} />
            <TaskOperations task={row} onChanged={() => void query.reload()} />
          </Space>
        ),
      }}
    />
  );
}

export function TaskLines({ row }: { row: TaskRow }) {
  return (
    <Space direction="vertical" style={{ width: '100%' }} size={4}>
      <Table
        size="small"
        rowKey="line_no"
        pagination={false}
        dataSource={row.lines}
        columns={[
          { title: '#', dataIndex: 'line_no', width: 50 },
          { title: '物料', width: 160,
            render: (_: unknown, line) => line.sku ?? line.product_id },
          { title: '数量', width: 110,
            render: (_: unknown, line) => <Quantity value={line.qty} uom={line.uom} /> },
          { title: '已确认', width: 110,
            render: (_: unknown, line) => <Quantity value={line.confirmed_qty} uom={line.uom} /> },
          { title: '已过账', width: 110,
            render: (_: unknown, line) => <Quantity value={line.posted_qty} uom={line.uom} /> },
          { title: '来源库位', dataIndex: 'from_code', width: 140,
            render: (value: string | null) => value ?? '—' },
          { title: '建议库位', dataIndex: 'suggested_code', width: 140,
            render: (value: string | null) => value ?? '—' },
          { title: '实际库位', dataIndex: 'actual_code', width: 140,
            render: (value: string | null) => value ?? '—' },
          { title: '状态', dataIndex: 'state', width: 100,
            render: (value: string) => <StatusTag state={value} /> },
        ]}
      />
    </Space>
  );
}

/** Legal operations on one task, by state. Every one of them is a real capability, and each is
 * offered only in the states the service accepts (otherwise the operator gets a refusal for a
 * button the console should not have shown). */
export function TaskOperations({ task, onChanged }: { task: TaskRow; onChanged: () => void }) {
  const open = !['posted', 'closed', 'cancelled'].includes(task.state);
  const confirmed = task.lines.some((line) => line.confirmed_qty && Number(line.confirmed_qty) > 0);
  const canAssign = ['created', 'assigned'].includes(task.state);
  const canPause = ['assigned', 'in_progress', 'exception'].includes(task.state);
  const canResume = task.state === 'paused';
  const canException = ['assigned', 'in_progress'].includes(task.state);
  const canTakeover = ['created', 'assigned', 'in_progress', 'paused', 'exception']
    .includes(task.state);
  const canConfirm = ['created', 'assigned', 'in_progress'].includes(task.state);
  // A pick is confirmed **and posted** by its own contract (`CAP-OUT-004`): the outbound line moves
  // BIN → STAGE in one step. Putaway and movement confirm first and post separately.
  const isPick = task.kind === 'pick';
  return (
    <Space wrap>
      {canAssign && (
        <OperationForm
          capabilityId="CAP-TASK-008"
          title={`分派任务 ${task.task_no}`}
          buttonLabel="分派"
          buttonProps={{ size: 'small' }}
          base={{ task_id: task.id }}
          fields={[
            { name: 'assignee', label: '执行人', rules: [{ required: true, message: '需要执行人' }] },
            { name: 'device', label: '设备（可选）' },
          ]}
          onDone={onChanged}
        />
      )}
      {canPause && (
        <OperationForm
          capabilityId="CAP-TASK-004"
          title={`暂停 ${task.task_no}`}
          buttonLabel="暂停"
          buttonProps={{ size: 'small' }}
          base={{ task_id: task.id, action: 'pause' }}
          fields={[{ name: 'reason', label: '原因', rules: [{ required: true, message: '需要原因' }] }]}
          payload={(values) => ({ ...values, action: 'pause' })}
          onDone={onChanged}
        />
      )}
      {canResume && (
        <OperationForm
          capabilityId="CAP-TASK-004"
          title={`恢复 ${task.task_no}`}
          buttonLabel="恢复"
          buttonProps={{ size: 'small' }}
          base={{ task_id: task.id }}
          fields={[]}
          payload={() => ({ action: 'resume' })}
          onDone={onChanged}
        />
      )}
      {canException && (
        <OperationForm
          capabilityId="CAP-TASK-004"
          title={`登记异常 ${task.task_no}`}
          buttonLabel="异常"
          buttonProps={{ size: 'small', danger: true }}
          base={{ task_id: task.id }}
          fields={[
            { name: 'reason', label: '异常原因', rules: [{ required: true, message: '需要原因' }] },
            { name: 'note', label: '说明（可选）' },
          ]}
          payload={(values) => ({ action: 'exception', ...values })}
          onDone={onChanged}
        />
      )}
      {canTakeover && (
        <OperationForm
          capabilityId="CAP-TASK-004"
          title={`人工接管 ${task.task_no}`}
          buttonLabel="人工接管"
          buttonProps={{ size: 'small' }}
          base={{ task_id: task.id }}
          fields={[
            { name: 'to_actor', label: '接管人',
              rules: [{ required: true, message: '需要接管人' }] },
            { name: 'from_actor', label: '原执行人（可选）' },
            { name: 'reason', label: '原因' },
          ]}
          payload={(values) => ({ action: 'takeover', ...values,
            reason: values.reason || undefined,
            from_actor: values.from_actor || undefined,
            to_actor: String(values.to_actor) })}
          onDone={onChanged}
        />
      )}
      {open && (
        <OperationForm
          capabilityId="CAP-TASK-009"
          title={`取消任务 ${task.task_no}`}
          buttonLabel="取消"
          buttonProps={{ size: 'small', danger: true }}
          base={{ task_id: task.id }}
          fields={[
            { name: 'reason', label: '取消原因', rules: [{ required: true, message: '需要原因' }] },
            { name: 'release_demand', label: '释放需求', initialValue: true,
              render: () => (
                <select className="ant-input" defaultValue="true">
                  <option value="true">是（需求可再次认领）</option>
                  <option value="false">否</option>
                </select>
              ) },
          ]}
          onDone={onChanged}
        />
      )}
      {canConfirm && isPick && (
        <OperationForm
          capabilityId="CAP-OUT-004"
          title={`拣货确认 ${task.task_no}`}
          buttonLabel="拣货确认"
          buttonProps={{ size: 'small' }}
          base={{ task_id: task.id }}
          description="确认一条拣货任务行的实拣数量；库存转入暂存位是随后独立的过账动作。"
          fields={[
            { name: 'line_no', label: '任务行', initialValue: task.lines[0]?.line_no ?? 1,
              rules: [{ required: true, message: '需要任务行' }] },
            { name: 'qty', label: '实拣数量', initialValue: task.lines[0]?.qty,
              rules: [{ required: true, message: '需要数量' }],
              render: () => <InputNumber min={0.0001} placeholder="实拣数量"
                style={{ width: 160 }} /> },
            { name: 'note', label: '说明（可选）' },
          ]}
          // decimals travel as strings on the wire (the contract's decimal shape)
          payload={(values) => ({ ...values, qty: String(values.qty),
            note: values.note || undefined })}
          onDone={onChanged}
        />
      )}
      {isPick && task.confirmed_lines > 0 && task.state !== 'posted' && (
        <OperationForm
          capabilityId="CAP-OUT-004"
          title={`拣货过账 ${task.task_no}`}
          buttonLabel="拣货过账"
          buttonProps={{ size: 'small', type: 'primary' }}
          base={{ task_id: task.id }}
          description="过账把已确认的拣货数量从库位转入暂存位；同一任务不能重复过账。"
          fields={[]}
          onDone={onChanged}
        />
      )}
      {canConfirm && !isPick && !confirmed && (
        <ConfirmTaskLineForm task={task} onDone={onChanged} />
      )}
      {open && confirmed && !isPick && (
        <OperationForm
          capabilityId={task.kind === 'putaway' ? 'CAP-PA-005' : 'CAP-MV-001'}
          title={`过账任务 ${task.task_no}`}
          buttonLabel="过账"
          buttonProps={{ size: 'small', type: 'primary' }}
          base={{ task_id: task.id }}
          fields={[]}
          description="过账是唯一会改变库存的动作；确认本身不移动任何数量。"
          onDone={onChanged}
        />
      )}

    </Space>
  );
}

function ConfirmTaskLineForm({ task, onDone }: { task: TaskRow; onDone: () => void }) {
  const { scope } = useSession();
  const line = task.lines[0];
  return (
    <OperationForm
      capabilityId="CAP-TASK-010"
      title={`确认任务行 ${task.task_no}`}
      buttonLabel="确认执行"
      buttonProps={{ size: 'small' }}
      base={{ task_id: task.id, line_no: line?.line_no ?? 1 }}
      description="确认是现场事实：数量、目标库位由执行人核对；过账仍是独立动作。"
      fields={[
        { name: 'qty', label: '实做数量', initialValue: line?.qty,
          rules: [{ required: true, message: '需要数量' }],
          render: () => <InputNumber min={0.0001} placeholder="实做数量"
            style={{ width: 160 }} /> },
        { name: 'to_location_id', label: '实际库位', rules: [{ required: true, message: '选择库位' }],
          render: () => <ObjectPicker kind="location" warehouseId={scope.warehouseId} /> },
        { name: 'evidence', label: '执行证据（可选）' },
      ]}
      payload={(values) => ({ ...values, qty: String(values.qty),
        evidence: values.evidence || undefined })}
      onDone={onDone}
    />
  );
}
