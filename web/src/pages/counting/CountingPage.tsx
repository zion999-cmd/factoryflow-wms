/**
 * Counting console (P0006.3 §9).
 *
 * A count is four separate steps and the screen keeps them visibly separate: **recorded** (a field
 * fact), **variance reviewed**, **adjustment approved**, **adjustment posted**. Nothing shows a
 * plan as finished because a number was typed; the adjustment's own posting decides that.
 */
import { Input, InputNumber, Space, Table, Tabs, Tag, Typography } from 'antd';
import { useState } from 'react';
import { Page } from '../../components/Page';
import { usePageBusinessContext } from '../../copilot/page-context';
import { StatusTag, stateLabel } from '../../components/StatusTag';
import { Quantity } from '../../components/Quantity';
import { DocumentWorkbench, StateFacts } from '../../components/console/DocumentWorkbench';
import { ObjectPicker } from '../../components/console/ObjectPicker';
import { OperationForm } from '../../components/console/OperationForm';
import { useConsoleQuery } from '../../components/console/useConsoleQuery';
import { useSession } from '../../app/session-context';
import { ApprovalAction } from '../../components/console/ApprovalAction';
import { IdentityPicker } from '../../components/console/IdentityPicker';
import { useSubmission } from '../../api/submission';
import { loadCounts, type CountPlanRow } from '../../api/console';

// `count_service` plan states: counting → closed, or cancelled.
const STATES = ['counting', 'closed', 'cancelled'];

export function CountingPage() {
  const [state, setState] = useState<string[]>([]);
  const [search, setSearch] = useState('');
  const query = useConsoleQuery((token, filters) => loadCounts(token, filters), { pageSize: 25 });
  const rows = (query.rows as { rows?: CountPlanRow[] }).rows ?? [];
  const { can, scope } = useSession();
  const [subject, setSubject] = useState<{ label: string; state: string } | null>(null);
  usePageBusinessContext({
    module: 'counting',
    warehouseId: scope.warehouseId,
    ownerId: scope.ownerId,
    subject: subject ? { kind: 'count_plan', id: subject.label, label: subject.label,
      state: subject.state } : undefined,
  });

  return (
    <Page
      title="盘点管理"
      breadcrumb={['仓储作业', '盘点']}
      description="实盘录入 → 差异复核 → 独立审批 → 实际过账：四步分开，未过账的盘点不算完成。"
    >
      <DocumentWorkbench<CountPlanRow>
        title="盘点计划"
        description="盘点范围内的库存会被冻结；冻结释放由关闭或取消动作完成。"
        filters={(
          <Space wrap>
            <Input.Search size="small" allowClear placeholder="计划号" style={{ width: 200 }}
              value={search} onChange={(event) => setSearch(event.target.value)}
              onSearch={(value) => query.apply({ search: value || undefined,
                status: state.length ? state : undefined })} />
            <Space size={4} wrap>
              {STATES.map((value) => (
                <Tag.CheckableTag key={value} checked={state.includes(value)}
                  onChange={(checked) => {
                    const next = checked ? [...state, value]
                      : state.filter((item) => item !== value);
                    setState(next);
                    query.apply({ status: next.length ? next : undefined,
                      search: search || undefined });
                  }}>{stateLabel(value)}</Tag.CheckableTag>
              ))}
            </Space>
          </Space>
        )}
        rows={rows}
        total={query.total}
        loading={query.loading}
        error={query.error}
        page={query.page}
        pageSize={query.pageSize}
        onPage={query.setPage}
        onPageSize={query.setPageSize}
        rowKey={(row) => row.id}
        empty="没有符合条件的盘点计划"
        rowWarning={(row) => row.variances.some((variance) => variance.state !== 'posted'
          && variance.state !== 'rejected')}
        extra={can('count.write') ? <CreatePlan onDone={() => void query.reload()} /> : null}
        columns={[
          { title: '计划号', dataIndex: 'plan_no', width: 180 },
          { title: '状态', dataIndex: 'state', width: 120,
            render: (value: string) => <StatusTag state={value} /> },
          { title: '方法', dataIndex: 'method', width: 100 },
          { title: '盘点范围', dataIndex: 'scope_count', width: 100 },
          { title: '已录入', dataIndex: 'result_count', width: 90 },
          { title: '差异行', width: 90,
            render: (_: unknown, row: CountPlanRow) => row.variances.length },
          { title: '未过账差异', width: 110,
            render: (_: unknown, row: CountPlanRow) => row.variances
              .filter((variance) => variance.state !== 'posted').length },
          { title: '阈值', dataIndex: 'review_threshold', width: 90 },
          { title: '创建', dataIndex: 'created_at', width: 170,
            render: (value: string | null) => value?.replace('T', ' ').slice(0, 19) ?? '—' },
        ]}
        detailTitle={(row) => `盘点计划 ${row.plan_no}`}
        onSelect={(row) => setSubject(row ? { label: row.plan_no, state: row.state } : null)}
        detail={(row) => <PlanDetail row={row} onChanged={() => void query.reload()} />}
      />
    </Page>
  );
}

function CreatePlan({ onDone }: { onDone: () => void }) {
  const { scope } = useSession();
  return (
    <OperationForm
      capabilityId="CAP-CNT-001"
      title="开启盘点计划"
      buttonLabel="开启盘点"
      buttonProps={{ type: 'primary', size: 'small' }}
      description="开启盘点会按范围建立库存冻结；冻结是真实占用，不是界面标记。"
      fields={[
        { name: 'plan_no', label: '计划号', rules: [{ required: true, message: '需要计划号' }] },
        { name: 'method', label: '方法', initialValue: 'location',
          render: () => (
            <select className="ant-input" defaultValue="location">
              <option value="location">整库位盘点</option>
              <option value="identity">按库存身份</option>
            </select>
          ) },
        { name: 'review_threshold', label: '差异复核阈值', initialValue: '0' },
        { name: 'locations', label: '盘点库位', rules: [{ required: true, message: '至少一个库位' }],
          help: '库位只能从可盘点的库位中选择；范围决定冻结对象。',
          render: () => <ObjectPicker kind="location" warehouseId={scope.warehouseId}
            placeholder="选择库位" /> },
        { name: 'note', label: '说明（可选）' },
      ]}
      payload={(values) => ({
        plan_no: values.plan_no,
        warehouse_id: scope.warehouseId ?? undefined,
        method: values.method,
        review_threshold: String(values.review_threshold ?? '0'),
        note: values.note || undefined,
        locations: values.locations ? [Number(values.locations)] : [],
      })}
      onDone={onDone}
    />
  );
}

function PlanDetail({ row, onChanged }: { row: CountPlanRow; onChanged: () => void }) {
  return (
    <>
      <StateFacts items={[
        { label: '计划状态', value: <StatusTag state={row.state} /> },
        { label: '方法', value: row.method },
        { label: '范围 / 已录入', value: `${row.scope_count} / ${row.result_count}` },
        { label: '差异阈值', value: row.review_threshold },
        { label: '创建', value: row.created_at?.replace('T', ' ').slice(0, 19) },
        { label: '关闭', value: row.closed_at?.replace('T', ' ').slice(0, 19) },
      ]} />

      <Tabs
        size="small"
        items={[
          {
            key: 'scope',
            label: `盘点范围（${row.scopes.length}）`,
            children: (
              <Table
                size="small"
                rowKey="id"
                pagination={false}
                dataSource={row.scopes}
                columns={[
                  { title: '库位', dataIndex: 'location_code', width: 170 },
                  { title: '库存身份', dataIndex: 'identity_id', width: 110 },
                  { title: '状态', dataIndex: 'state', width: 110,
                    render: (value: string) => <StatusTag state={value} /> },
                  { title: '冻结', dataIndex: 'frozen', width: 90,
                    render: (value: boolean) => (value ? <Tag color="orange">已冻结</Tag>
                      : <Tag>已释放</Tag>) },
                  { title: '操作', width: 200, render: (_: unknown, scopeRow) => (
                    <RecordForm planId={row.id} scope={scopeRow} onDone={onChanged} />
                  ) },
                ]}
              />
            ),
          },
          {
            key: 'results',
            label: `实盘记录（${row.results.length}）`,
            children: (
              <Table
                size="small"
                rowKey="id"
                pagination={false}
                dataSource={row.results}
                columns={[
                  { title: '库位', dataIndex: 'location_code', width: 160 },
                  { title: '轮次', dataIndex: 'round', width: 70 },
                  { title: '账面', width: 110,
                    render: (_: unknown, line) => <Quantity value={line.book_qty} uom={line.uom} /> },
                  { title: '实盘', width: 110,
                    render: (_: unknown, line) => <Quantity value={line.counted_qty} uom={line.uom} /> },
                  { title: '盘点人', dataIndex: 'counted_by', width: 120 },
                  { title: '证据', dataIndex: 'evidence_ref', width: 140,
                    render: (value: string | null) => value ?? '—' },
                  { title: '状态', dataIndex: 'state', width: 100,
                    render: (value: string) => <StatusTag state={value} /> },
                ]}
              />
            ),
          },
          {
            key: 'variances',
            label: `差异与调整（${row.variances.length}）`,
            children: (
              <Table
                size="small"
                rowKey="id"
                pagination={false}
                dataSource={row.variances}
                columns={[
                  { title: '库位', dataIndex: 'location_code', width: 150 },
                  { title: '账面', dataIndex: 'book_qty', width: 90 },
                  { title: '实盘', dataIndex: 'counted_qty', width: 90 },
                  { title: '差异', dataIndex: 'delta', width: 90 },
                  { title: '单位', dataIndex: 'uom', width: 70 },
                  { title: '状态', dataIndex: 'state', width: 110,
                    render: (value: string) => <StatusTag state={value} /> },
                  { title: '复核人', dataIndex: 'reviewed_by', width: 110,
                    render: (value: string | null) => value ?? '—' },
                  { title: '调整', width: 180, render: (_: unknown, variance) => (
                    <Space direction="vertical" size={2}>
                      {variance.adjustments.map((adjustment) => (
                        <span key={adjustment.id}>
                          <Tag>{adjustment.qty_delta}</Tag>
                          <StatusTag state={adjustment.state} />
                        </span>
                      ))}
                      <VarianceOps plan={row} variance={variance} onDone={onChanged} />
                    </Space>
                  ) },
                ]}
              />
            ),
          },
        ]}
      />

      <Space style={{ marginTop: 12 }} wrap>
        {row.state !== 'closed' && row.state !== 'cancelled' && (
          <OperationForm
            capabilityId="CAP-CNT-011"
            title={`关闭盘点 ${row.plan_no}`}
            buttonLabel="关闭并释放冻结"
            buttonProps={{ size: 'small' }}
            base={{ plan_id: row.id, close: true }}
            description="关闭前所有差异必须完成调整过账；关闭会释放盘点冻结。"
            fields={[{ name: 'reason', label: '说明（可选）' }]}
            onDone={onChanged}
          />
        )}
        {row.state !== 'closed' && row.state !== 'cancelled' && (
          <OperationForm
            capabilityId="CAP-CNT-011"
            title={`取消盘点 ${row.plan_no}`}
            buttonLabel="取消盘点"
            buttonProps={{ size: 'small', danger: true }}
            base={{ plan_id: row.id, close: false }}
            fields={[{ name: 'reason', label: '取消原因',
              rules: [{ required: true, message: '需要原因' }] }]}
            onDone={onChanged}
          />
        )}
      </Space>
    </>
  );
}

function RecordForm({ planId, scope, onDone }: {
  planId: number; scope: CountPlanRow['scopes'][number]; onDone: () => void;
}) {
  return (
    <OperationForm
      capabilityId="CAP-CNT-002"
      title={`录入实盘（${scope.location_code ?? scope.location_id}）`}
      buttonLabel="录入实盘"
      buttonProps={{ size: 'small', type: 'link' }}
      base={{ plan_id: planId, location_id: scope.location_id }}
      description="实盘只是现场事实：录入不会改变库存，差异需要复核与审批。"
      fields={[
        // A plan freezes a *location*; the counted quantity belongs to one inventory identity,
        // so the counter names the identity explicitly (the scope row may not carry one).
        { name: 'identity_id', label: '库存身份',
          rules: [{ required: true, message: '选择库存身份' }],
          render: (form) => (
            <IdentityPicker
              onChange={(id, row) => {
                form.setFieldValue('identity_id', id);
                if (row) form.setFieldValue('location_id', row.location_id);
              }} />
          ) },
        { name: 'counted_qty', label: '实盘数量',
          rules: [{ required: true, message: '需要实盘数量' }],
          render: () => <InputNumber min={0} placeholder="实盘数量" style={{ width: 160 }} /> },
        { name: 'uom', label: '单位', initialValue: 'EA' },
        { name: 'counted_by', label: '盘点人',
          rules: [{ required: true, message: '需要盘点人' }] },
        { name: 'evidence_ref', label: '证据引用（可选）' },
        { name: 'recount', label: '是否复盘', initialValue: false,
          render: () => (
            <select className="ant-input" defaultValue="false">
              <option value="false">初盘</option>
              <option value="true">复盘</option>
            </select>
          ) },
      ]}
      payload={(values) => ({
        identity_id: Number(values.identity_id),
        location_id: Number(values.location_id ?? scope.location_id),
        counted_qty: String(values.counted_qty),
        uom: values.uom,
        counted_by: values.counted_by,
        evidence_ref: values.evidence_ref || undefined,
        recount: String(values.recount) === 'true',
      })}
      onDone={onDone}
    />
  );
}

/** Approving a count adjustment: independent approval, then the adjustment exists to be posted. */
function CountAdjustmentApproval({ varianceId, onDone }:
{ varianceId: number; onDone: () => void }) {
  const { write } = useSubmission();
  const payload = { variance_id: varianceId, reason: 'count variance adjustment' };
  return (
    <ApprovalAction
      capabilityId="CAP-CNT-009"
      payload={payload}
      label="申请调整审批"
      executeLabel="批准后生成调整"
      description="审批绑定差异 id；批准后生成调整单，过账仍是独立动作（库存不会在批准时改变）。"
      onExecute={async (approvalToken, approved) => {
        const outcome = await write('CAP-CNT-009', approved, { approvalToken });
        if (outcome.kind === 'done') onDone();
      }}
    />
  );
}

function VarianceOps({ variance, onDone }: {
  plan: CountPlanRow; variance: CountPlanRow['variances'][number]; onDone: () => void;
}) {
  const { can, canAll } = useSession();
  return (
    <Space wrap size={4}>
      {can('count.review') && variance.state === 'open' && (
        <OperationForm
          capabilityId="CAP-CNT-003"
          title="复核差异"
          buttonLabel="复核"
          buttonProps={{ size: 'small', type: 'link' }}
          base={{ variance_id: variance.id }}
          fields={[
            { name: 'accept', label: '结论', initialValue: 'true',
              render: () => (
                <select className="ant-input" defaultValue="true">
                  <option value="true">接受差异</option>
                  <option value="false">拒绝（要求复盘）</option>
                </select>
              ) },
            { name: 'reason_code', label: '原因代码',
              rules: [{ required: true, message: '需要原因' }] },
            { name: 'reviewed_by', label: '复核人',
              rules: [{ required: true, message: '需要复核人' }] },
          ]}
          payload={(values) => ({ ...values, accept: String(values.accept) === 'true' })}
          onDone={onDone}
        />
      )}
      {can('count.approve') && variance.state === 'reviewed' && (
        <CountAdjustmentApproval varianceId={variance.id} onDone={onDone} />
      )}
      {can('count.post') && variance.adjustments.some((item) => item.state !== 'posted') && (
        <OperationForm
          capabilityId="CAP-CNT-010"
          title="过账盘点调整"
          buttonLabel="过账调整"
          buttonProps={{ size: 'small', type: 'link' }}
          base={{ adjustment_id: variance.adjustments.find((item) => item.state !== 'posted')?.id }}
          description="过账会写入真实库存流水；同一调整不能重复过账。"
          fields={[]}
          onDone={onDone}
        />
      )}
      {canAll(['count.post']) && variance.state === 'posted' && (
        <Tag color="green">已过账</Tag>
      )}
      {!can('count.review') && !can('count.approve') && (
        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
          仅可查看
        </Typography.Text>
      )}
    </Space>
  );
}
