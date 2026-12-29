/**
 * Putaway console (P0006.3 §5.3).
 *
 * Putaway is a *task*: the recommendation is advice, confirmation is a field fact, and posting is
 * what moves stock. The screen shows the suggested location and the actual location separately so
 * the two can never be confused, and a confirmed-but-unposted task looks exactly like one - because
 * that is the state in which a stock error is usually introduced.
 */
import { TaskExecutor, accountPayload } from '../operations/TaskExecutor';
import { Link } from 'react-router-dom';
import { ReportIncident } from '../inventory/IncidentsPage';
import { FlowProgress } from '../../components/console/FlowProgress';
import { Crossdock } from './Crossdock';
import { PickConfirmation } from '../outbound/PickConfirmation';
import { shortReasons } from '../outbound/pickEvidence';
import { Alert, Button, Card, Input, InputNumber, Select, Space, Table, Tag, Typography } from 'antd';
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
import { executionFacts, pendingLines, qualityName } from './putawayFacts';
import { loadInbound, loadTasks, type InboundConsole, type PutawayDemandRow, type TaskRow } from '../../api/console';

export function PutawayPage() {
  const { scopeGeneration } = useSession();
  return <PutawayWork key={scopeGeneration} />;
}

function PutawayWork() {
  const { scope, can } = useSession();
  usePageBusinessContext({ module: 'putaway', warehouseId: scope.warehouseId,
    ownerId: scope.ownerId });
  const [ids, setIds] = useState<number[]>([]);

  const queue = useConsoleQuery(
    (token, filters) => loadInbound(token, { ...filters, limit: 1, offset: 0, owner_id: scope.ownerId,
      queue_offset: filters.offset, queue_limit: filters.limit }),
    { pageSize: 25, totalOf: result => result.demand_queue.total },
  );
  const tasks = useConsoleQuery(
    (token, filters) => loadTasks(token, { ...filters, owner_id: scope.ownerId, kind: ['putaway'] }),
    { pageSize: 25 },
  );
  const demands = (queue.rows as { demand_queue?: { rows: PutawayDemandRow[]; total: number } })
    .demand_queue;
  const selected = (demands?.rows ?? []).filter(row => ids.includes(row.id));
  const stale = selected.length !== ids.length;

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
                  disabled: !scope.warehouseId || queue.loading || !selected.length || stale }}
                base={{ demand_ids: selected.map((row) => row.id),
                  warehouse_id: scope.warehouseId ?? undefined }}
                fields={[]}
                description="一个需求只能被认领一次；被拒绝说明它已被其他任务占用。"
                onDone={() => {
                  setIds([]);
                  void queue.reload();
                  void tasks.reload();
                }}
              />
            )}
            <Button size="small" onClick={() => { setIds([]); void queue.reload(); void tasks.reload(); }}>刷新</Button>
          </Space>
        )}
      >
        <Input.Search allowClear maxLength={120} placeholder="收货单、物料、容器、批次或序列号"
          style={{ width: 380, maxWidth: '100%', marginBottom: 10 }}
          onSearch={value => { setIds([]); queue.apply({ queue_search: value.trim() }); }} />
        {!scope.warehouseId && <Alert type="info" message="请先选择作业仓库再创建任务。" />}
        {stale && <Alert type="warning" message="已选需求发生变化，请刷新后重新选择。" />}
        {queue.error && <Alert type="error" showIcon message={queue.error} />}
        <Table<PutawayDemandRow>
          size="small"
          rowKey="id"
          loading={queue.loading}
          dataSource={demands?.rows ?? []}
          scroll={{ x: 1420 }}
          pagination={{ current: queue.page + 1, pageSize: queue.pageSize, total: queue.total,
            showSizeChanger: true, pageSizeOptions: [10, 25, 50, 100],
            onChange: (page, size) => {
              setIds([]);
              if (size !== queue.pageSize) queue.setPageSize(size);
              else queue.setPage(page - 1);
            } }}
          rowSelection={{ selectedRowKeys: ids, onChange: keys => setIds(keys.map(Number)),
            getCheckboxProps:r=>({disabled:r.flow?.ready===false}) }}
          expandable={demands?.rows.some(r=>r.flow)?{rowExpandable:r=>!!r.flow,
            expandedRowRender:r=><Space direction="vertical" style={{width:'100%'}}>
              <FlowProgress flow={r.flow}/>
              {r.flow?.state==='pending' && can('approval.decide') &&
                <OperationForm clearOnClose title="核实收货交接" buttonLabel="核实收货交接" capabilityId="CAP-DOC-004"
                  description={r.receipt_no+' · '+r.sku+' · '+r.qty+' '+r.uom}
                  base={{action:'handover',demand_id:r.id,flow_version:r.flow.version,warehouse_id:r.warehouse_id,owner_id:r.owner_id}}
                  fields={[{name:'note',label:'核实依据',rules:[{required:true}],render:()=><Input maxLength={200}/>}]} onDone={()=>void queue.reload()}/>}
              {r.flow?.target==='inspected'&&<Link to="/inbound/inspection">核对实际检验与放行</Link>}
              {r.flow?.target==='investigated' && (r.flow.history.some(e=>e.action==='incident')?
                <Link to="/incidents">跟踪异常结案</Link>:<ReportIncident row={r} done={()=>void queue.reload()}/>)}
            </Space>}:undefined}
          columns={[
            { title: '收货单', dataIndex: 'receipt_no', width: 170 },
            { title: '行', dataIndex: 'line_no', width: 60 },
            ...(demands?.rows.some(r=>r.flow)?[{title:'后续流程',width:152,render:(_:unknown,row:PutawayDemandRow)=>
              row.flow?<Tag color={row.flow.overdue?'red':row.flow.ready?'green':'orange'}>{row.flow.overdue?'已超时 · ':''}{row.flow.title}</Tag>:'—'}]:[]),
            { title: '批次 / 序列号', render: (_, row) => [row.lot_code, row.serial_no].filter(Boolean).join(' / ') || '—' },
            { title: '物料', width: 200,
              render: (_: unknown, row) => row.sku ?? '未知物料' },
            { title: '货主', dataIndex: 'owner_code', width: 100 },
            { title: '质量', dataIndex: 'quality_status', width: 110,
              render: (value: string | null) => (
                value === 'QUARANTINE' ? <Tag color="gold">待检</Tag> : <Tag>{qualityName(value)}</Tag>
              ) },
            { title: '数量', width: 130,
              render: (_: unknown, row) => <Quantity value={row.qty} uom={row.uom} /> },
            { title: '容器', dataIndex: 'hu_code', width: 130,
              render: (value: string | null) => value ?? '散货' },
            { title: '当前库位', dataIndex: 'location_code', width: 150,
              render: (value: string | null) => value ?? '收货暂存' },
            { title: '状态', dataIndex: 'state', width: 100,
              render: (value: string) => <StatusTag state={value} /> },
          ]}
        />
        {!queue.loading && !stale && selected.length > 0 && (
          <RecommendationPanel demands={selected} />
        )}
        {!queue.loading && !stale && selected.length === 1 && selected[0] && (
          <Crossdock key={selected[0].id} demand={selected[0]}
            refresh={() => { setIds([]); void queue.reload(); }} />
        )}
      </Card>

      <Card size="small" style={{ marginTop: 12 }} title="上架任务">
        {tasks.error && <Alert type="error" message={tasks.error} />}
        <TaskTable query={tasks} onChanged={() => { setIds([]); void queue.reload(); }} />
      </Card>
    </Page>
  );
}

function RecommendationPanel({ demands }: { demands: PutawayDemandRow[] }) {
  const [chosen, setChosen] = useState<number>();
  const demand = demands.find(row => row.id === chosen) ?? (demands.length === 1 ? demands[0] : null);
  const { data, loading, error } = useCapabilityRead<InboundConsole>('CAP-WEB-001', demand ? {
    warehouse_id: demand.warehouse_id, owner_id: demand.owner_id, demand_id: demand.id,
    receipt_id: demand.receipt_id, limit: 1, queue_limit: 1,
  } : null);
  const current = data?.demand_queue.rows.find(row => row.id === demand?.id);
  return (
    <Space wrap style={{ marginTop: 10 }}>
      <Typography.Text strong>上架建议</Typography.Text>
      {demands.length > 1 && <Select aria-label="查看上架建议" placeholder="选择一条收货明细"
        style={{ minWidth: 300 }} value={demand?.id} onChange={setChosen}
        options={demands.map(row => ({ value: row.id, label: [row.receipt_no, '第 ' + row.line_no + ' 行',
          row.sku, row.hu_code, row.lot_code, row.serial_no, qualityName(row.quality_status),
          row.qty + ' ' + row.uom].filter(Boolean).join(' · ') }))} />}
      {demand && (loading ? '正在核对库存…' : error ? <Alert type="warning" message={error} /> :
        current ? current.suggested_code ?
          <span>建议库位 <strong>{current.suggested_code}</strong>，{current.suggested_reason}。现场仍需核对。</span>
          : '暂无合法推荐，请核实库位限制。' : '该需求已变化，请刷新队列。')}
    </Space>
  );
}

export function TaskTable({ query, kinds, onChanged }: { query: ReturnType<typeof useConsoleQuery>;
  onChanged?: () => void;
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
        { title: '类型', dataIndex: 'kind', width: 100, render: value => <StatusTag state={value} /> },
        { title: '状态', dataIndex: 'state', width: 110,
          render: (value: string) => <StatusTag state={value} /> },
        { title: '执行人/设备', width: 140,
          render: (_: unknown, row) => row.assigned_to ?? row.device ?? '未分派' },
        { title: '行数', dataIndex: 'line_count', width: 70 },
        { title: '已确认行', dataIndex: 'confirmed_lines', width: 90 },
        { title: '已过账行', dataIndex: 'posted_lines', width: 90 },
        { title: '来源', width: 140,
          render: (_: unknown, row) => row.kind === 'putaway' ? row.receipt_no ?? '未知收货单' :
            `${row.source_type ?? '—'} ${row.source_id ?? ''}` },
        { title: '创建', dataIndex: 'created_at', width: 170,
          render: (value: string | null) => value?.replace('T', ' ').slice(0, 19) ?? '—' },
        ...(kinds === undefined ? [] : []),
      ]}
      expandable={{
        expandedRowRender: (row) => (
          <Space direction="vertical" style={{ width: '100%' }}>
            <TaskLines row={row} />
            <TaskOperations task={row} onChanged={() => { void query.reload(); onChanged?.(); }} />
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
        scroll={{ x: 1350 }}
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
          ...(row.kind === 'putaway' ? [
            { title: '质量与实物', width: 205, render: (_: unknown, line: TaskRow['lines'][number]) =>
              [qualityName(line.quality_status), line.hu_code, line.lot_code, line.serial_no].filter(Boolean).join(' · ') },
            { title: '确认人', render: (_: unknown, line: TaskRow['lines'][number]) => line.confirmed_by ?? '—' },
          ] : []),
          ...(row.kind === 'pick' ? [
            { title: '实拣人', render: (_: unknown, line: TaskRow['lines'][number]) =>
              line.confirmed_by ?? (line.pick_difference == null ? '—' : '未知') },
            { title: '短拣与说明', render: (_: unknown, line: TaskRow['lines'][number]) =>
              <Space wrap>{line.short_reason && <Tag color="gold">{shortReasons[line.short_reason]}
                {' '}<Quantity value={line.pick_difference} uom={line.uom} /></Tag>}{line.confirmation_note}</Space> },
          ] : []),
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
  const { can } = useSession();
  const mayPick = can('task.execute') && can('task.post');
  const open = !['posted', 'closed', 'cancelled'].includes(task.state);
  const putaway = task.kind === 'putaway';
  const confirmed = task.lines.some(line => line.state === 'confirmed');
  const unconfirmed = pendingLines(task.lines);
  const canAssign = ['created', 'assigned'].includes(task.state);
  const canPause = ['assigned', 'in_progress', 'exception'].includes(task.state);
  const canResume = task.state === 'paused';
  const canException = ['assigned', 'in_progress'].includes(task.state);
  const canTakeover = ['created', 'assigned', 'in_progress', 'paused', 'exception']
    .includes(task.state);
  const canConfirm = ['created', 'assigned', 'in_progress'].includes(task.state);
  // CAP-OUT-004 confirms a specified line. A separate task-level call posts confirmed quantities.
  const isPick = task.kind === 'pick';
  return (
    <Space wrap>
      {can('task.write') && canAssign && (
        <OperationForm
          capabilityId="CAP-TASK-008"
          clearOnClose
          payload={values => {
            const { code, ...account } = accountPayload(values.assignee, task.assigned_to);
            return { ...account, assignee: code, device: values.device || undefined };
          }}
          title={`分派任务 ${task.task_no}`}
          buttonLabel="分派"
          buttonProps={{ size: 'small' }}
          base={{ task_id: task.id }}
          fields={[
            { name: 'assignee', label: '执行人', render: () => <TaskExecutor taskId={task.id} />, rules: [{ required: true, message: '需要执行人' }] },
            { name: 'device', label: '设备（可选）' },
          ]}
          onDone={onChanged}
        />
      )}
      {can('task.execute') && canPause && (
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
      {can('task.execute') && canResume && (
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
      {can('task.execute') && canException && (
        <OperationForm
          capabilityId="CAP-TASK-004"
          title={`登记异常 ${task.task_no}`}
          buttonLabel="异常"
          buttonProps={{ size: 'small', danger: true }}
          base={{ task_id: task.id, action: 'exception' }}
          fields={[
            { name: 'reason', label: '异常原因', rules: [{ required: true, message: '需要原因' }] },
          ]}
          onDone={onChanged}
        />
      )}
      {can('task.execute') && canTakeover && (
        <OperationForm
          capabilityId="CAP-TASK-004"
          clearOnClose
          title={`人工接管 ${task.task_no}`}
          buttonLabel="人工接管"
          buttonProps={{ size: 'small' }}
          base={{ task_id: task.id }}
          fields={[
            { name: 'to_actor', label: '接管人', render: () => <TaskExecutor taskId={task.id} />,
              rules: [{ required: true, message: '需要接管人' }] },
            { name: 'reason', label: '交接原因', rules: [{ required: true, message: '请说明交接原因' }] },
          ]}
          payload={values => {
            const { code, ...account } = accountPayload(values.to_actor, task.assigned_to);
            return { ...account, action: 'takeover', reason: values.reason,
              from_actor: task.assigned_to || undefined, to_actor: code };
          }}
          onDone={onChanged}
        />
      )}
      {open && can('task.write') && !task.lines.some(line => line.state === 'posted') && (
        <OperationForm
          capabilityId="CAP-TASK-009"
          title={`取消任务 ${task.task_no}`}
          buttonLabel="取消"
          buttonProps={{ size: 'small', danger: true }}
          base={{ task_id: task.id }}
          fields={[
            { name: 'reason', label: '取消原因', rules: [{ required: true, message: '需要原因' }] },
          ]}
          onDone={onChanged}
        />
      )}
      {mayPick && isPick && (canConfirm || task.state === 'partially_posted') &&
        <PickConfirmation task={task} onDone={onChanged} />}
      {mayPick && isPick && ['created', 'assigned', 'in_progress', 'confirmed', 'partially_posted'].includes(task.state)
        && task.lines.some(line => line.state === 'confirmed') && (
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
      {can('task.execute') && canConfirm && !isPick && (putaway || !confirmed) &&
        (putaway ? unconfirmed : task.lines.slice(0, 1)).map(line =>
          <ConfirmTaskLineForm key={line.line_no} task={task} line={line} onDone={onChanged} />)}
      {open && confirmed && !isPick && (!putaway || (can('task.post') &&
        ['in_progress', 'confirmed'].includes(task.state))) && (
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

function ConfirmTaskLineForm({ task, line, onDone }: {
  task: TaskRow; line: TaskRow['lines'][number]; onDone: () => void;
}) {
  return (
    <OperationForm
      capabilityId="CAP-TASK-010"
      title={`确认任务行 ${task.task_no}`}
      buttonLabel={task.lines.length === 1 ? '确认执行' : '确认第 ' + line.line_no + ' 行'}
      buttonProps={{ size: 'small' }}
      base={{ task_id: task.id, line_no: line?.line_no ?? 1 }}
      description={['第 ' + line.line_no + ' 行', line.sku, line.quality_status && qualityName(line.quality_status),
        line.hu_code, line.lot_code, line.serial_no, line.from_code, line.suggested_code &&
        '建议 ' + line.suggested_code, line.hu_id ? '请核实整托实物及同一目标' : '核对实际数量及库位后另行过账'].filter(Boolean).join(' · ')}
      fields={[
        { name: 'qty', label: '实做数量', initialValue: line?.qty,
          rules: [{ required: true, message: '需要数量' }],
          render: () => <InputNumber min={0.0001} max={Number(line.qty)} stringMode placeholder="实做数量"
            style={{ width: 160 }} /> },
        { name: 'to_location_id', label: '实际库位', rules: [{ required: true, message: '选择库位' }],
          render: () => <ObjectPicker kind="location" warehouseId={task.warehouse_id} /> },
        { name: 'evidence', label: '执行证据（可选）', render: () => <Input maxLength={200} /> },
      ]}
      payload={values => ({ ...values, ...executionFacts(values.qty, values.evidence) })}
      onDone={onDone}
    />
  );
}
