import { useSearchParams } from 'react-router-dom';
/**
 * Counting console (P0006.3 §9, P0007 §5.12).
 *
 * Two audiences, two views:
 * - reviewers / supervisors (`count.read`) see the full evidence: book snapshot, difference,
 *   review, approval, posting, progress and accuracy;
 * - counters (only `count.execute`) use the blind workbench: expected items, the location and
 *   identity facts, and their own recorded observations - never a book quantity or a difference.
 *
 * A count is four separate steps and the screen keeps them visibly separate: **recorded** (a field
 * fact), **variance reviewed**, **adjustment approved**, **adjustment posted**. Nothing shows a
 * plan as finished because a number was typed; every expected item counted and the adjustment's
 * own posting decide that.
 */
import { Alert, Button, Descriptions, Form, Input, InputNumber, Pagination, Select, Space, Table, Tabs, Tag, Typography } from 'antd';
import type { FormInstance } from 'antd';
import { useCallback, useEffect, useState } from 'react';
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
import { invokeRead } from '../../api/commands';
import { useSubmission } from '../../api/submission';
import { describeError } from '../../api/errors';
import {
  loadCounts, loadCountProgress, loadCountWorklist,
  type CountIdentity, type CountPlanItemRow, type CountPlanRow, type CountProgress, type CountWorklist,
  type CountWorklistItem,
} from '../../api/console';

// `count_service` plan states: counting → closed, or cancelled.
const STATES = ['counting', 'closed', 'cancelled'];

const SCOPE_LABELS: Record<string, string> = {
  warehouse: '全仓', zone: '指定库区', locations: '指定库位', product: '指定物料',
};
const POLICY_LABELS: Record<string, string> = {
  full: '全部库位', cycle: '循环盘点（有货库位）', spot: '抽盘',
};

export function CountingPage() {
  const { can } = useSession();
  if (!can('count.read')) return <BlindWorkbench />;
  return <CountingConsole />;
}

function CountingConsole() {
  const [state, setState] = useState<string[]>([]);
  const [params] = useSearchParams();
  const [search, setSearch] = useState(params.get('search') ?? '');
  const query = useConsoleQuery((token, filters) => loadCounts(token, { ...filters, summary_only: true }), { initial: {search:search||undefined}, pageSize: 25 });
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
        description="盘点范围内的库存会被冻结；关闭或取消时只释放本计划建立的冻结。"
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
        rowWarning={(row) => row.open_variance_count > 0}
        extra={can('count.write') ? <CreatePlan onDone={() => void query.reload()} /> : null}
        columns={[
          { title: '计划号', dataIndex: 'plan_no', width: 170 },
          { title: '状态', dataIndex: 'state', width: 110,
            render: (value: string) => <StatusTag state={value} /> },
          { title: '范围', width: 130,
            render: (_: unknown, row: CountPlanRow) => (
              `${SCOPE_LABELS[row.scope_kind ?? ''] ?? row.method} · ${
                scopeCountText(row)}` ) },
          { title: '策略', width: 160,
            render: (_: unknown, row: CountPlanRow) =>
              `${POLICY_LABELS[row.policy ?? 'full'] ?? row.policy}${row.policy === 'spot'
                ? `（${row.sample_size} 个库位）` : ''}` },
          { title: '应盘项目', width: 110,
            render: (_: unknown, row: CountPlanRow) => (
              `${row.counted_item_count ?? 0} / ${row.item_count ?? 0}`) },
          { title: '分派', width: 120,
            render: (_: unknown, row: CountPlanRow) => row.assigned_to ?? '—' },
          { title: '未结差异', width: 90, dataIndex: 'open_variance_count' },
          { title: '创建', dataIndex: 'created_at', width: 160,
            render: (value: string | null) => value?.replace('T', ' ').slice(0, 19) ?? '—' },
        ]}
        detailTitle={(row) => `盘点计划 ${row.plan_no}`}
        onSelect={(row) => setSubject(row ? { label: row.plan_no, state: row.state } : null)}
        detail={(row) => <PlanEvidence key={row.id} summary={row} onChanged={() => void query.reload()} />}
      />
    </Page>
  );
}

function scopeCountText(row: CountPlanRow): string {
  const kind = row.scope_kind ?? 'locations';
  if (kind === 'warehouse') return '全仓库位';
  if (kind === 'zone') return `${row.scope_count} 个库位`;
  if (kind === 'product') return `${row.scope_count} 个库位`;
  return `${row.scope_count} 个库位`;
}

function CreatePlan({ onDone }: { onDone: () => void }) {
  const { scope } = useSession();
  return (
    <OperationForm
      capabilityId="CAP-CNT-001"
      title="开启盘点计划"
      buttonLabel="开启盘点"
      buttonProps={{ type: 'primary', size: 'small' }}
      description="服务端按范围确定应盘库位与应盘项目并冻结整库位库存；范围整体授权，不做裁剪。"
      fields={[
        { name: 'plan_no', label: '计划号', rules: [{ required: true, message: '需要计划号' }] },
        { name: 'scope_kind', label: '盘点范围', initialValue: 'locations',
          render: () => (
            <select className="ant-input" defaultValue="locations">
              <option value="warehouse">全仓</option>
              <option value="zone">指定库区</option>
              <option value="locations">指定库位</option>
              <option value="product">指定物料</option>
            </select>
          ) },
        { name: 'scope_target', label: '范围目标',
          help: '全仓纳入该仓库全部在用库位；库区/物料/库位由服务端解析为实际应盘范围。',
          render: (form) => <ScopeTargetField form={form} warehouseId={scope.warehouseId} /> },
        { name: 'policy', label: '盘点策略', initialValue: 'full',
          render: () => (
            <select className="ant-input" defaultValue="full">
              <option value="full">全部库位</option>
              <option value="cycle">循环盘点（有货库位）</option>
              <option value="spot">抽盘</option>
            </select>
          ) },
        { name: 'sample_size', label: '抽样库位数（抽盘时）',
          render: () => <InputNumber min={1} placeholder="抽样数量" style={{ width: 160 }} /> },
        { name: 'review_threshold', label: '差异复核阈值', initialValue: '0' },
        { name: 'note', label: '说明（可选）' },
      ]}
      payload={(values) => {
        const kind = String(values.scope_kind ?? 'locations');
        const policy = String(values.policy ?? 'full');
        return {
          plan_no: values.plan_no,
          warehouse_id: scope.warehouseId ?? undefined,
          scope_kind: kind,
          policy,
          sample_size: policy === 'spot' && values.sample_size
            ? Number(values.sample_size) : undefined,
          zone_id: kind === 'zone' && values.scope_target
            ? Number(values.scope_target) : undefined,
          product_id: kind === 'product' && values.scope_target
            ? Number(values.scope_target) : undefined,
          locations: kind === 'locations' && values.scope_target
            ? [Number(values.scope_target)] : undefined,
          review_threshold: String(values.review_threshold ?? '0'),
          note: values.note || undefined,
        };
      }}
      onDone={onDone}
    />
  );
}

function ScopeTargetField({ form, warehouseId, value, onChange }: {
  form: FormInstance; warehouseId?: number | null;
  value?: number | null; onChange?: (next: number | null) => void;
}) {
  const kind = String(Form.useWatch('scope_kind', form) ?? 'locations');
  if (kind === 'warehouse') {
    return <Typography.Text type="secondary">全仓：将纳入该仓库全部在用库位</Typography.Text>;
  }
  if (kind === 'zone') {
    return <ObjectPicker kind="zone" warehouseId={warehouseId} value={value}
      onChange={(next) => onChange?.(next)} placeholder="选择库区" />;
  }
  if (kind === 'product') {
    return <ObjectPicker kind="product" warehouseId={warehouseId} value={value}
      onChange={(next) => onChange?.(next)} placeholder="选择物料" />;
  }
  return <ObjectPicker kind="location" warehouseId={warehouseId} value={value}
    onChange={(next) => onChange?.(next)} placeholder="选择库位" />;
}

function ProgressPanel({ planId, reloadKey }: { planId: number; reloadKey: number }) {
  const { token } = useSession();
  const [data, setData] = useState<CountProgress | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    if (!token) return;
    void loadCountProgress(token, planId)
      .then((next) => { setData(next); setError(null); })
      .catch((cause) => setError(describeError(cause)));
  }, [token, planId, reloadKey]);
  if (error) return <Typography.Text type="danger">{error}</Typography.Text>;
  if (!data) return <Typography.Text type="secondary">读取进度…</Typography.Text>;
  if (data.recovery_issue) return <Alert type="warning" message="历史盘点范围待核实"
    description={data.recovery_issue + '。请核对原始记录，未核实前不能正常关闭。'} />;
  return (
    <Descriptions size="small" column={3} bordered>
      <Descriptions.Item label="应盘 / 已盘 / 待盘">
        {data.progress.expected_items} / {data.progress.counted_items} / {data.progress.pending_items}
      </Descriptions.Item>
      <Descriptions.Item label="复盘项目 / 发现项">
        {data.progress.revised_items} / {data.progress.found_items}
      </Descriptions.Item>
      <Descriptions.Item label="待复盘 / 待复核">
        {data.waiting.recount} / {data.waiting.review}
      </Descriptions.Item>
      <Descriptions.Item label="待审批 / 待过账">
        {data.waiting.approval} / {data.waiting.posting}
      </Descriptions.Item>
      <Descriptions.Item label="盘点准确率（按最终有效实盘）" span={2}>
        {data.accuracy.length === 0
          ? '数据不足（暂无有效实盘）'
          : data.accuracy.map((row) => (
            `${row.uom}：${row.accurate_items}/${row.counted_items} 项相符 · ${
              row.accuracy_percent ?? '—'}%`)).join('；')}
      </Descriptions.Item>
    </Descriptions>
  );
}

function PlanEvidence({ summary, onChanged }: { summary: CountPlanRow; onChanged: () => void }) {
  const { token } = useSession();
  const [data, setData] = useState<CountPlanRow | null>(null);
  const [error, setError] = useState('');
  useEffect(() => {
    let active = true;
    setError('');
    void loadCounts(token, { plan_id: summary.id, warehouse_id: summary.warehouse_id }).then((page) => {
      if (!active) return;
      const row = page.rows.find((r) => r.id === summary.id);
      if (row) setData(row);
      else setError('无法读取该计划，请刷新并核对当前授权。');
    }).catch((cause) => { if (active) setError(describeError(cause)); });
    return () => { active = false; };
  }, [token, summary]);
  if (error) return <Alert type="error" message={error} />;
  if (!data) return <Typography.Text>正在读取盘点明细…</Typography.Text>;
  return <PlanDetail row={data} onChanged={onChanged} />;
}

function describeIdentity(value: CountIdentity | null, empty = '空库位核实') {
  if (!value) return empty;
  return [value.sku, value.owner, value.lot && `批次 ${value.lot}`,
    value.serial && `序列 ${value.serial}`, value.hu && `容器 ${value.hu}`,
    stateLabel(value.quality)].filter(Boolean).join(' · ');
}

const detailPage = { defaultPageSize: 25, hideOnSinglePage: true, showSizeChanger: true };

function PlanDetail({ row, onChanged }: { row: CountPlanRow; onChanged: () => void }) {
  const { can } = useSession();
  const [reloadKey, setReloadKey] = useState(0);
  const changed = useCallback(() => {
    setReloadKey((value) => value + 1);
    onChanged();
  }, [onChanged]);
  const items = row.items ?? [];
  return (
    <>
      <StateFacts items={[
        { label: '计划状态', value: <StatusTag state={row.state} /> },
        { label: '范围', value: `${SCOPE_LABELS[row.scope_kind ?? ''] ?? row.method} · ${
          scopeCountText(row)}` },
        { label: '策略', value: `${POLICY_LABELS[row.policy ?? 'full'] ?? row.policy}${
          row.policy === 'spot' ? `（${row.sample_size} 个库位）` : ''}` },
        { label: '应盘 / 已盘', value: `${row.counted_item_count ?? 0} / ${row.item_count ?? 0}` },
        { label: '分派', value: row.assigned_to ?? '未分派' },
        { label: '认领', value: row.claimed_at?.replace('T', ' ').slice(0, 19) ?? '—' },
        { label: '创建', value: row.created_at?.replace('T', ' ').slice(0, 19) },
        { label: '关闭', value: row.closed_at?.replace('T', ' ').slice(0, 19) },
      ]} />

      <Tabs
        size="small"
        items={[
          {
            key: 'items',
            label: `应盘项目（${items.length}）`,
            children: (
              <Table
                size="small"
                rowKey={(item) => item.id}
                pagination={detailPage}
                dataSource={items}
                columns={[
                  { title: '库位', dataIndex: 'location_code', width: 160 },
                  { title: '库存身份', dataIndex: 'identity', width: 205,
                    render: (value: CountIdentity | null) => describeIdentity(value) },
                  { title: '单位', dataIndex: 'uom', width: 80,
                    render: (value: string | null) => value ?? '—' },
                  { title: '状态', dataIndex: 'state', width: 110,
                    render: (value: string) => <StatusTag state={value} /> },
                  { title: '操作', width: 220, render: (_: unknown, item) => (
                    row.state === 'counting' && can('count.execute') ? <RecordItemForm plan={row} item={item} onDone={changed} /> : null
                  ) },
                ]}
              />
            ),
          },
          {
            key: 'progress',
            label: '进度与准确率',
            children: <ProgressPanel planId={row.id} reloadKey={reloadKey} />,
          },
          {
            key: 'scope',
            label: `盘点范围（${row.scopes.length}）`,
            children: (
              <Table
                size="small"
                rowKey="id"
                pagination={detailPage}
                dataSource={row.scopes}
                columns={[
                  { title: '库位', dataIndex: 'location_code', width: 170 },
                  { title: '库存身份', dataIndex: 'identity', width: 205,
                    render: (value: CountIdentity | null) => describeIdentity(value, '整库位') },
                  { title: '状态', dataIndex: 'state', width: 110,
                    render: (value: string) => <StatusTag state={value} /> },
                  { title: '冻结', dataIndex: 'frozen', width: 90,
                    render: (value: boolean) => (value ? <Tag color="orange">已冻结</Tag>
                      : <Tag>已释放</Tag>) },
                  { title: '操作', width: 220, render: (_: unknown, scopeRow) => (
                    row.state === 'counting' && can('count.execute') ? <RecordForm planId={row.id} scope={scopeRow} onDone={changed} /> : null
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
                pagination={detailPage}
                dataSource={row.results}
                columns={[
                  { title: '库位', dataIndex: 'location_code', width: 160 },
                  { title: '库存身份', dataIndex: 'identity', width: 205,
                    render: (value: CountIdentity | null) => describeIdentity(value) },
                  { title: '轮次', dataIndex: 'round', width: 70 },
                  { title: '账面', width: 110,
                    render: (_: unknown, line) => <Quantity value={line.book_qty} uom={line.uom ?? ''} /> },
                  { title: '实盘', width: 110,
                    render: (_: unknown, line) => <Quantity value={line.counted_qty} uom={line.uom ?? ''} /> },
                  { title: '盘点人', dataIndex: 'counted_by', width: 130 },
                  { title: '证据', dataIndex: 'evidence_ref', width: 130,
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
                pagination={detailPage}
                dataSource={row.variances}
                columns={[
                  { title: '库位', dataIndex: 'location_code', width: 140 },
                  { title: '库存身份', dataIndex: 'identity', width: 190, render: (v: CountIdentity | null) => describeIdentity(v) },
                  { title: '账面', dataIndex: 'book_qty', width: 80 },
                  { title: '实盘', dataIndex: 'counted_qty', width: 80 },
                  { title: '差异', dataIndex: 'delta', width: 80 },
                  { title: '单位', dataIndex: 'uom', width: 70 },
                  { title: '状态', dataIndex: 'state', width: 110,
                    render: (value: string) => <StatusTag state={value} /> },
                  { title: '复核人 / 原因', width: 160,
                    render: (_: unknown, variance) => (
                      <span>{variance.reviewed_by ?? '—'}{variance.reason_code
                        ? ` · ${variance.reason_code}` : ''}</span>) },
                  { title: '调整', width: 200, render: (_: unknown, variance) => (
                    <Space direction="vertical" size={2}>
                      {variance.adjustments.map((adjustment) => (
                        <span key={adjustment.id}>
                          <Tag>{adjustment.qty_delta}</Tag>
                          <StatusTag state={adjustment.state} />
                        </span>
                      ))}
                      <VarianceOps plan={row} variance={variance} onDone={changed} />
                    </Space>
                  ) },
                ]}
              />
            ),
          },
        ]}
      />

      <Space style={{ marginTop: 12 }} wrap>
        {row.state === 'counting' && can('count.write') && (
          <OperationForm
            capabilityId="CAP-CNT-014"
            title={`分派盘点 ${row.plan_no}`}
            buttonLabel="分派盘点任务"
            buttonProps={{ size: 'small' }}
            base={{ plan_id: row.id }}
            description="被分派人必须是有效在职账号，并具备本计划仓库与货主的数据范围。"
            fields={[{ name: 'assignee', label: '被分派人账号',
              rules: [{ required: true, message: '需要账号' }] }]}
            onDone={changed}
          />
        )}
        {row.state === 'counting' && can('count.execute') && (
          <OperationForm
            capabilityId="CAP-CNT-015"
            title={`认领盘点 ${row.plan_no}`}
            buttonLabel="认领任务"
            buttonProps={{ size: 'small' }}
            base={{ plan_id: row.id }}
            description="认领人始终是当前登录账号本人。"
            fields={[]}
            onDone={changed}
          />
        )}
        {row.state !== 'closed' && row.state !== 'cancelled' && (
          <OperationForm
            capabilityId="CAP-CNT-011"
            title={`关闭盘点 ${row.plan_no}`}
            buttonLabel="关闭并释放冻结"
            buttonProps={{ size: 'small' }}
            base={{ plan_id: row.id, close: true }}
            description="关闭前所有应盘项目必须核清、所有差异必须处理完毕；关闭只释放本计划的盘点冻结。"
            fields={[{ name: 'reason', label: '说明（可选）' }]}
            onDone={changed}
          />
        )}
        {row.state !== 'closed' && row.state !== 'cancelled' && (
          <OperationForm
            capabilityId="CAP-CNT-011"
            title={`取消盘点 ${row.plan_no}`}
            buttonLabel="取消盘点"
            buttonProps={{ size: 'small', danger: true }}
            base={{ plan_id: row.id, close: false }}
            description="取消保留全部实盘证据与已发生的合法过账，只释放本计划的盘点冻结。"
            fields={[{ name: 'reason', label: '取消原因',
              rules: [{ required: true, message: '需要原因' }] }]}
            onDone={changed}
          />
        )}
      </Space>
    </>
  );
}

function RecordItemForm({ plan, item, onDone }: {
  plan: CountPlanRow; item: CountPlanItemRow; onDone: () => void;
}) {
  const empty = item.identity_id === null;
  const hasResult = (plan.results ?? []).some((result) =>
    result.state === 'counted' && result.location_id === item.location_id
    && result.identity_id === item.identity_id);
  return (
    <OperationForm
      capabilityId="CAP-CNT-002"
      title={`录入实盘（${item.location_code ?? item.location_id}${
        empty ? ' · 空库位核实' : ''}）`}
      buttonLabel={empty ? '空库位核实' : (hasResult ? '复盘' : '录入实盘')}
      buttonProps={{ size: 'small', type: 'link' }}
      base={{ plan_id: plan.id, location_id: item.location_id,
        identity_id: item.identity_id }}
      description={empty
        ? '空库位必须实地核实：应记为 0；发现实物请逐项指明库存身份后录入实盘。'
        : '实盘只是现场事实：录入不会改变库存，差异由复核与审批处理。'}
      fields={[
        { name: 'counted_qty', label: '实盘数量', initialValue: empty ? '0' : undefined,
          rules: [{ required: true, message: '需要实盘数量' }],
          render: () => <InputNumber min={0} placeholder="实盘数量" style={{ width: 160 }} /> },
        { name: 'evidence_ref', label: '证据引用（可选）' },
        { name: 'recount', label: '类型', initialValue: hasResult ? 'true' : 'false',
          render: () => (
            <select className="ant-input" defaultValue={hasResult ? 'true' : 'false'}>
              <option value="false">初次实盘</option>
              <option value="true">复盘（保留原盘记录）</option>
            </select>
          ) },
      ]}
      payload={(values) => ({
        counted_qty: String(values.counted_qty),
        evidence_ref: values.evidence_ref || undefined,
        recount: String(values.recount) === 'true',
        uom: item.uom ?? undefined,
      })}
      onDone={onDone}
    />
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
      description="审批绑定差异；审批人须独立于盘点记录人与复核人。批准后生成调整单，过账仍是独立动作。"
      onExecute={async (approvalToken, approved) => {
        const outcome = await write('CAP-CNT-009', approved, { approvalToken });
        if (outcome.kind === 'done') onDone();
      }}
    />
  );
}

function VarianceOps({ plan, variance, onDone }: {
  plan: CountPlanRow; variance: CountPlanRow['variances'][number]; onDone: () => void;
}) {
  const { can } = useSession();
  if (plan.state !== 'counting') return null;
  return (
    <Space wrap size={4}>
      {can('count.review') && variance.state === 'open' && (
        <OperationForm
          capabilityId="CAP-CNT-003"
          title="复核差异"
          buttonLabel="复核"
          buttonProps={{ size: 'small', type: 'link' }}
          base={{ variance_id: variance.id }}
          description="复核人是当前登录账号本人，不能是实盘记录人；非零差异须写明原因。"
          fields={[
            { name: 'accept', label: '结论', initialValue: 'true',
              render: () => (
                <select className="ant-input" defaultValue="true">
                  <option value="true">接受差异</option>
                  <option value="false">拒绝（要求复盘）</option>
                </select>
              ) },
            { name: 'reason_code', label: '差异原因',
              rules: [{ required: true, message: '需要原因' }] },
            { name: 'evidence_ref', label: '证据引用（可选）' },
          ]}
          payload={(values) => ({
            accept: String(values.accept) === 'true',
            reason_code: values.reason_code,
            evidence_ref: values.evidence_ref || undefined,
          })}
          onDone={onDone}
        />
      )}
      {can('count.approve') && variance.state === 'reviewed' && (
        <CountAdjustmentApproval varianceId={variance.id} onDone={onDone} />
      )}
      {can('count.post') && variance.adjustments.some((item) => item.state === 'approved') && (
        <OperationForm
          capabilityId="CAP-CNT-010"
          title="过账盘点调整"
          buttonLabel="过账调整"
          buttonProps={{ size: 'small', type: 'link' }}
          base={{ adjustment_id: variance.adjustments.find((item) => item.state === 'approved')?.id }}
          description="过账会写入真实库存流水；同一调整不能重复过账。"
          fields={[]}
          onDone={onDone}
        />
      )}
      {variance.state === 'closed' && (
        <Tag color="green">已处理完毕</Tag>
      )}
    </Space>
  );
}

// -------------------------------------------------------------------------------------------
// Blind workbench: the counter's execution view. No book figure, no difference, ever.
// -------------------------------------------------------------------------------------------

type Finding = CountIdentity & { identity_id: number; uom: string };

function FindingPicker({ form, planId, value, onChange }: {
  form: FormInstance; planId: number; value?: number; onChange?: (id?: number) => void;
}) {
  const { token } = useSession();
  const location = Form.useWatch('location_id', form);
  const [sku, setSku] = useState('');
  const [offset, setOffset] = useState(0);
  const [choices, setChoices] = useState<{ identities: Finding[]; total: number }>();
  const [error, setError] = useState('');
  useEffect(() => {
    form.setFieldValue('identity_id', undefined);
    setChoices(undefined); setOffset(0); setError('');
  }, [form, location]);
  useEffect(() => {
    if (!location || !sku.trim()) return;
    const abort = new AbortController();
    const timer = setTimeout(() => {
      void invokeRead<{ identities: Finding[]; total: number }>(token, 'CAP-CNT-012',
        { plan_id: planId, location_id: Number(location), finding_sku: sku.trim(), finding_offset: offset },
        { signal: abort.signal }).then(({ result }) => {
          if (!abort.signal.aborted) setChoices(result);
        }).catch((cause) => { if (!abort.signal.aborted) setError(describeError(cause)); });
    }, 250);
    return () => { clearTimeout(timer); abort.abort(); };
  }, [token, planId, location, offset, sku]);
  const clear = () => { onChange?.(undefined); setChoices(undefined); setError(''); };
  return <Space direction="vertical" style={{ width: '100%' }}>
    <Input placeholder="现场物料编码" disabled={!location} value={sku} onChange={(e) => {
      clear(); setSku(e.target.value); setOffset(0);
    }} />
    {error && <Alert type="error" message={error} />}
    <Select style={{ width: '100%' }} value={value} onChange={onChange} disabled={!choices}
      placeholder="核对实物并选择" notFoundContent="未找到对应身份，请核对物料和库位"
      options={choices?.identities.map((item) => ({ value: item.identity_id,
        label: describeIdentity(item) + ' · ' + item.uom }))} />
    <Pagination size="small" hideOnSinglePage total={choices?.total ?? 0} pageSize={25}
      current={offset / 25 + 1} showSizeChanger={false} onChange={(page) => {
        clear(); setOffset((page - 1) * 25);
      }} />
  </Space>;
}

function BlindWorkbench() {
  const [params] = useSearchParams();
  const code=params.get('search');
  const [locationScan,scan]=useState('');
  const { token, can, scope } = useSession();
  const [plans, setPlans] = useState<CountWorklist['plans']>([]);
  const [selected, setSelected] = useState<number | null>(null);
  const [work, setWork] = useState<CountWorklist | null>(null);
  const [error, setError] = useState<string | null>(null);

  const reloadPlans = useCallback(() => {
    if (!token) return;
    void loadCountWorklist(token, {})
      .then((next) => { setPlans(next.plans ?? []); setError(null); })
      .catch((cause) => setError(describeError(cause)));
  }, [token]);

  const reloadWork = useCallback((planId: number | null) => {
    if (!token || planId === null) return;
    void loadCountWorklist(token, { plan_id: planId })
      .then((next) => { setWork(next); setError(null); })
      .catch((cause) => setError(describeError(cause)));
  }, [token]);

  useEffect(() => { reloadPlans(); }, [reloadPlans]);
  useEffect(() => { reloadWork(selected); }, [reloadWork, selected]);

  const refresh = () => { reloadPlans(); reloadWork(selected); };

  usePageBusinessContext({
    module: 'counting',
    warehouseId: scope.warehouseId,
    ownerId: scope.ownerId,
    subject: work?.plan ? { kind: 'count_plan', id: work.plan.plan_no,
      label: work.plan.plan_no, state: work.plan.state } : undefined,
  });

  if (selected !== null && work?.plan) {
    const active = work.plan.state === 'counting';
    const locations = Array.from(new Map((work.items ?? []).map((row) =>
      [row.location_id, { id: row.location_id, code: row.location_code ?? String(row.location_id) }]))
      .values());
    return (
      <Page
        title="盘点执行"
        breadcrumb={['仓储作业', '盘点执行']}
        description="盲盘：这里只列出应盘项目与自己的实盘记录，实地清点后录入实盘数量。"
      >
        <Space direction="vertical" style={{ width: '100%' }} size="middle">
          <Space wrap>
            <Button onClick={() => { setSelected(null); scan(''); setWork(null); reloadPlans(); }}>
              返回任务列表
            </Button>
            <Typography.Text strong>计划 {work.plan.plan_no}</Typography.Text>
            <StatusTag state={work.plan.state} />
            <Tag>{SCOPE_LABELS[work.plan.scope_kind] ?? work.plan.scope_kind}</Tag>
            <Tag>{POLICY_LABELS[work.plan.policy] ?? work.plan.policy}</Tag>
            {work.plan.assigned_to
              ? <Tag color={work.plan.assigned_to ? 'blue' : 'default'}>
                被分派人：{work.plan.assigned_to}</Tag>
              : <Tag>未分派</Tag>}
          </Space>
          <Space wrap>
            <Typography.Text>
              应盘 {work.progress?.expected_items ?? 0} 项 · 已盘 {work.progress?.counted_items ?? 0} 项 ·
              待盘 {work.progress?.pending_items ?? 0} 项
            </Typography.Text>
          </Space>
          {work.plan.state === 'counting' && can('count.execute') && (
            <OperationForm
              capabilityId="CAP-CNT-015"
              title={`认领盘点 ${work.plan.plan_no}`}
              buttonLabel="认领任务"
              buttonProps={{ size: 'small', type: 'primary' }}
              base={{ plan_id: work.plan.id }}
              description="认领人始终是当前登录账号本人；已分派给他人的任务不能认领。"
              fields={[]}
              onDone={refresh}
            />
          )}
          {active && (<>
          <Input.Search placeholder="扫描应盘库位或物料" allowClear onSearch={v=>scan(v.trim())}/>
          <Table<CountWorklistItem>
            size="small"
            rowKey={(row) => `${row.location_id}-${row.identity_id ?? 'empty'}`}
            pagination={detailPage}
            dataSource={(work.items ?? []).filter(row=>!locationScan||row.location_code===locationScan||row.sku===locationScan)}
            columns={[
              { title: '库位', dataIndex: 'location_code', width: 140 },
              { title: '物料', width: 150,
                render: (_: unknown, row: CountWorklistItem) => row.identity_id === null
                  ? <Tag>空库位核实</Tag>
                  : (row.sku ?? row.product_id) },
              { title: '名称', dataIndex: 'product_name', width: 140,
                render: (value: string | null) => value ?? '—' },
              { title: '批次', dataIndex: 'lot_code', width: 110,
                render: (value: string | null) => value ?? '—' },
              { title: '序列', dataIndex: 'serial_no', width: 110,
                render: (value: string | null) => value ?? '—' },
              { title: '质量', dataIndex: 'quality_status', width: 110,
                render: (value: string | null) => value ?? '—' },
              { title: '容器', dataIndex: 'hu_code', width: 110,
                render: (value: string | null) => value ?? '—' },
              { title: '状态', dataIndex: 'state', width: 90,
                render: (value: string) => <StatusTag state={value} /> },
              { title: '我的实盘', width: 150,
                render: (_: unknown, row: CountWorklistItem) => row.result
                  ? `第 ${row.result.round} 轮：${row.result.counted_qty} ${row.result.uom ?? ''}`
                  : '—' },
              { title: '操作', width: 170, render: (_: unknown, row: CountWorklistItem) => (
                <OperationForm
                  capabilityId="CAP-CNT-002"
                  title={`录入实盘（${row.location_code ?? row.location_id}${
                    row.identity_id === null ? ' · 空库位核实' : ''}）`}
                  buttonLabel={row.state === 'counted' ? '复盘' : '录入实盘'}
                  buttonProps={{ size: 'small', type: 'link' }}
                  base={{ plan_id: work.plan!.id, location_id: row.location_id,
                    identity_id: row.identity_id }}
                  description={row.identity_id === null
                    ? '空库位核实只能记 0；发现实物请用下方“发现未入账实物”逐项指明库存身份。'
                    : '录入只记现场事实，不改库存；复盘保留原盘记录并替代该项目的有效结论。'}
                  fields={[
                    { name: 'counted_qty', label: '实盘数量',
                      initialValue: row.identity_id === null ? '0' : undefined,
                      rules: [{ required: true, message: '需要实盘数量' }],
                      render: () => <InputNumber min={0} placeholder="实盘数量"
                        style={{ width: 160 }} /> },
                    { name: 'evidence_ref', label: '证据引用（可选）' },
                    { name: 'recount', label: '类型', initialValue: row.state === 'counted' ? 'true' : 'false',
                      render: () => (
                        <select className="ant-input" defaultValue={row.state === 'counted' ? 'true' : 'false'}>
                          <option value="false">初次实盘</option>
                          <option value="true">复盘（保留原盘记录）</option>
                        </select>
                      ) },
                  ]}
                  payload={(values) => ({
                    counted_qty: String(values.counted_qty),
                    uom: row.uom ?? undefined,
                    evidence_ref: values.evidence_ref || undefined,
                    recount: String(values.recount) === 'true',
                  })}
                  onDone={refresh}
                />
              ) },
            ]}
          />
          {(work.found ?? []).length > 0 && (
            <>
              <Typography.Title level={5}>已记录的未入账实物</Typography.Title>
              <Table<CountWorklistItem>
                size="small"
                rowKey={(row) => `found-${row.result?.result_id ?? row.identity_id}`}
                pagination={false}
                dataSource={work.found}
                columns={[
                  { title: '库位', dataIndex: 'location_code', width: 140 },
                  { title: '物料', dataIndex: 'sku', width: 150 },
                  { title: '批次', dataIndex: 'lot_code', width: 110,
                    render: (value: string | null) => value ?? '—' },
                  { title: '序列', dataIndex: 'serial_no', width: 110,
                    render: (value: string | null) => value ?? '—' },
                  { title: '质量', dataIndex: 'quality_status', width: 110 },
                  { title: '容器', dataIndex: 'hu_code', width: 110,
                    render: (value: string | null) => value ?? '—' },
                  { title: '我的实盘', width: 150,
                    render: (_: unknown, row: CountWorklistItem) => row.result
                      ? `第 ${row.result.round} 轮：${row.result.counted_qty} ${row.result.uom ?? ''}`
                      : '—' },
                  { title: '操作', width: 160, render: (_: unknown, row: CountWorklistItem) => (
                    <OperationForm
                      capabilityId="CAP-CNT-002"
                      title={`复盘发现项（${row.location_code ?? row.location_id}）`}
                      buttonLabel="复盘"
                      buttonProps={{ size: 'small', type: 'link' }}
                      base={{ plan_id: work.plan!.id, location_id: row.location_id,
                        identity_id: row.identity_id }}
                      fields={[
                        { name: 'counted_qty', label: '实盘数量',
                          rules: [{ required: true, message: '需要实盘数量' }],
                          render: () => <InputNumber min={0} style={{ width: 160 }} /> },
                        { name: 'evidence_ref', label: '证据引用（可选）' },
                      ]}
                      payload={(values) => ({
                        counted_qty: String(values.counted_qty),
                        uom: row.uom ?? undefined,
                        evidence_ref: values.evidence_ref || undefined,
                        recount: true,
                      })}
                      onDone={refresh}
                    />
                  ) },
                ]}
              />
            </>
          )}
          <OperationForm
            capabilityId="CAP-CNT-002"
            title="发现未入账实物"
            buttonLabel="发现未入账实物"
            buttonProps={{ size: 'small' }}
            description="发现实物必须指明真实库存身份（物料、批次、序列、质量、容器均已登记）；不得用盘点推断新的可用库存。"
            fields={[
              { name: 'location_id', label: '库位',
                rules: [{ required: true, message: '需要库位' }],
                render: () => (
                  <select className="ant-input" defaultValue="">
                    <option value="">选择库位</option>
                    {locations.map((loc) => (
                      <option key={loc.id} value={loc.id}>{loc.code}</option>
                    ))}
                  </select>
                ) },
              { name: 'identity_id', label: '库存身份',
                rules: [{ required: true, message: '请选择与实物一致的身份' }],
                render: (form) => <FindingPicker form={form} planId={work.plan!.id} /> },
              { name: 'counted_qty', label: '实盘数量',
                rules: [{ required: true, message: '需要实盘数量' }],
                render: () => <InputNumber min={0} style={{ width: 160 }} /> },
              { name: 'evidence_ref', label: '证据引用（可选）' },
              { name: 'recount', label: '类型', initialValue: 'false',
                render: () => <select className="ant-input">
                  <option value="false">初次实盘</option>
                  <option value="true">交接后复盘</option>
                </select> },
            ]}
            payload={(values) => ({
              plan_id: work.plan!.id,
              location_id: Number(values.location_id),
              identity_id: Number(values.identity_id),
              counted_qty: String(values.counted_qty),
              evidence_ref: values.evidence_ref || undefined,
              recount: String(values.recount) === 'true',
            })}
            onDone={refresh}
          />
          </>)}
        </Space>
      </Page>
    );
  }

  return (
    <Page
      title="盘点执行"
      breadcrumb={['仓储作业', '盘点执行']}
      description="盲盘：选择要执行的盘点任务，实地清点并录入实盘数量。"
    >
      {error && <Typography.Text type="danger">{error}</Typography.Text>}
      <Table
        size="small"
        rowKey={(row) => row.id}
        pagination={false}
        dataSource={(plans ?? []).filter(row=>!code||row.plan_no===code)}
        locale={{ emptyText: '当前没有可执行的盘点任务' }}
        columns={[
          { title: '计划号', dataIndex: 'plan_no', width: 180 },
          { title: '状态', dataIndex: 'state', width: 110,
            render: (value: string) => <StatusTag state={value} /> },
          { title: '分派', dataIndex: 'assigned_to', width: 140,
            render: (value: string | null, row) => value
              ? `${value}${row.mine ? '（我）' : ''}` : '未分派' },
          { title: '应盘 / 已盘 / 待盘', width: 180,
            render: (_: unknown, row) =>
              `${row.expected_items} / ${row.counted_items} / ${row.pending_items}` },
          { title: '认领', width: 110,
            render: (_: unknown, row) => row.claimed_at?.replace('T', ' ').slice(0, 19) ?? '—' },
          { title: '操作', width: 150, render: (_: unknown, row) => (
            <Button size="small" type="link" onClick={() => setSelected(row.id)}>
              进入执行
            </Button>
          ) },
        ]}
      />
    </Page>
  );
}
