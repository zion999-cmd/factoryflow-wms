/**
 * Strategy and optimisation console (P0006.3 §12).
 *
 * Everything here is a *recommendation surface* over algorithms that already exist in the core:
 * putaway scoring, ABC turnover, wave planning, layout optimisation. The console never re-implements
 * one, never invents a chart from random data, and never applies a plan on the user's behalf - an
 * apply is a separate, explicit, authorised step.
 */
import { Alert, Button, Card, Input, InputNumber, Select, Space, Table, Tabs, Tag, Typography } from 'antd';
import { useState } from 'react';
import { Page } from '../../components/Page';
import { usePageBusinessContext } from '../../copilot/page-context';
import { StatusTag } from '../../components/StatusTag';
import { ObjectPicker } from '../../components/console/ObjectPicker';
import { OperationForm } from '../../components/console/OperationForm';
import { useCapabilityRead } from '../../components/console/useCapabilityRead';
import { useSession } from '../../app/session-context';
import { IdentityPicker } from '../../components/console/IdentityPicker';
import { RoutePanel } from './RoutePanel';
import { FactsTable } from '../../components/console/FactsTable';

export function StrategyPage() {
  const { scope, scopeGeneration } = useSession();
  usePageBusinessContext({ module: 'strategy', warehouseId: scope.warehouseId,
    ownerId: scope.ownerId });
  return (
    <Page
      title="策略与优化"
      breadcrumb={['分析与智能', '策略']}
      description="策略能力来自已结案的核心服务：推荐不等于执行，计划不等于任务，任务不等于过账。"
    >
      <Tabs
        items={[
          { key: 'slotting', label: '上架策略', children: <SlottingPanel key={scopeGeneration} /> },
          { key: 'routes', label: '库区路由与工位', children: <RoutePanel key={scopeGeneration}/> },
          { key: 'abc', label: 'ABC 与周转', children: <AbcPanel key={scopeGeneration} /> },
          { key: 'wave', label: '波次与分区拣选', children: <WavePanel /> },
          { key: 'layout', label: '布局优化', children: <LayoutPanel /> },
        ]}
      />
    </Page>
  );
}

const weightLabels: Record<string, string> = {
  distance: '距离', utilization: '利用率', abc_match: 'ABC 匹配', empty_location: '空库位',
  pick_sequence: '拣选顺序', fixed_assignment: '固定库位', same_product: '同物料', same_lot: '同批次',
};
type Policy = { warehouse_id: number; owner_id: number;
  strategy: { version: number | null; weights: Record<string, number>; enabled: boolean } };
function SlottingPanel() {
  const { scope, canAll, owners } = useSession();
  const [productId, setProductId] = useState<number | null>(null);
  const [productOwnerId, setProductOwnerId] = useState<number | null>(null);
  const [identityId, setIdentityId] = useState<number | null>(null);
  const [qty, setQty] = useState('1');
  const [uom, setUom] = useState('EA');
  const owner = productOwnerId ?? scope.ownerId;
  const config = useCapabilityRead<Policy>('CAP-RES-013', scope.warehouseId && owner
    ? { action: 'get_config', warehouse_id: scope.warehouseId, owner_id: owner } : null);
  const current = config.data && config.data.warehouse_id === scope.warehouseId &&
    config.data.owner_id === owner ? config.data.strategy : null;
  const ownerName = owners.find(o => o.id === owner)?.code;
  // Recommendation uses the *real* product, quantity, unit and (when known) the stock identity:
  // a fixed qty=1/EA would describe a different load than the one being put away.
  // The recommendation is for a real warehouse, product, owner and load - not a synthetic query.
  const recommend = useCapabilityRead<{ candidates?: Candi[] } | Candi[]>(
    'CAP-RES-013', productId && scope.warehouseId && owner ? {
      action: 'recommend', warehouse_id: scope.warehouseId, product_id: productId,
      owner_id: productOwnerId ?? scope.ownerId ?? undefined, qty, uom,
      identity_id: identityId ?? undefined,
    } : null);
  if (!scope.warehouseId) {
    return <Alert type="info" showIcon message="请先选择仓库，再查看上架策略和推荐库位。" />;
  }
  const envelope = recommend.data as
    { candidates?: Candi[]; rejected?: Rejected[] } | Candi[] | null;
  const rows: Candi[] = Array.isArray(envelope) ? envelope : (envelope?.candidates ?? []);
  const rejected: Rejected[] = Array.isArray(envelope) ? [] : (envelope?.rejected ?? []);

  return (
    <Space direction="vertical" style={{ width: '100%' }} size={12}>
      <Card size="small" title="上架策略配置"
        extra={current && canAll(['strategy.manage', 'stock.read']) && (
          <OperationForm
            key={[scope.warehouseId, owner, current.version].join('-')}
            capabilityId="CAP-RES-015"
            title="更新上架策略"
            buttonLabel="更新配置"
            buttonProps={{ size: 'small', disabled: config.loading }}
            description={<>货主 {ownerName} · 版本 {current.version ?? 0}。仅影响后续候选评分，实物限制仍须逐次核验。</>}
            fields={[
              { name: 'enabled', label: '策略状态', initialValue: current.version ? current.enabled : true,
                render: () => <Select options={[{ value: true, label: '启用' }, { value: false, label: '停用' }]} /> },
              ...Object.entries(weightLabels).map(([name, label]) => ({
                name, label: label + '权重', initialValue: current.weights[name],
                rules: [{ required: true }], render: () => <InputNumber min={0} max={1000000} />,
              })),
            ]}
            payload={({ enabled, ...weights }) => ({ action: 'set_config', enabled, weights,
              warehouse_id: scope.warehouseId, owner_id: owner, expected_version: current.version ?? 0 })}
            onDone={() => { void config.reload(); void recommend.reload(); }}
          />
        )}>
        {config.error && <Alert type="warning" showIcon message={config.error} />}
        {!owner && <Alert type="info" message="请先选择货主，或在下方选择该货主的物料。" />}
        {current && <FactsTable title="当前策略参数" data={{
          货主: ownerName, 版本: current.version ?? '未配置', 状态: current.enabled ? '已启用' : '停用',
          ...Object.fromEntries(Object.entries(weightLabels).map(([k, label]) => [label, current.weights[k]])),
        }} />}
      </Card>

      <Card size="small" title="库位推荐与评分解释"
        extra={(
          <Space wrap>
            <ObjectPicker id="strategy-product" kind="product" placeholder="物料"
              ownerId={scope.ownerId}
              onChange={(value, row) => {
                setProductId(value);
                setIdentityId(null);
                // the recommendation is for the product's owner, which the picker knows
                setProductOwnerId((row?.owner_id as number | undefined) ?? null);
              }} />
            <IdentityPicker key={productId} value={identityId} warehouseId={scope.warehouseId} productId={productId} ownerId={productOwnerId ?? scope.ownerId}
              onChange={(value) => setIdentityId(value)} placeholder="库存身份（可选）" />
            <Input size="small" value={qty} onChange={(event) => setQty(event.target.value)}
              style={{ width: 90 }} placeholder="数量" />
            <Input size="small" value={uom} onChange={(event) => setUom(event.target.value)}
              style={{ width: 70 }} placeholder="单位" />
            <Button size="small" onClick={() => void recommend.reload()}>重新计算</Button>
          </Space>
        )}>
        {recommend.error && <Alert type="warning" showIcon message={recommend.error} />}
        <Table<Candi>
          size="small"
          rowKey={(row) => String(row.location_id ?? row.code)}
          pagination={false}
          dataSource={rows}
          locale={{ emptyText: '选择物料后查看推荐' }}
          columns={[
            { title: '库位', width: 190,
              render: (_: unknown, row: Candi) => row.code ?? row.location_code ?? '—' },
            { title: '评分', width: 90,
              render: (_: unknown, row: Candi) => row.score ?? '—' },
            { title: '拣选顺序', dataIndex: 'pick_sequence', width: 100,
              render: (value?: number | null) => value ?? '—' },
            { title: '评分依据',
              render: (_: unknown, row: Candi) => (
                <span style={{ fontSize: 12 }}>
                  {row.explanation?.filter(s => /^(上架优先区|备选区)/.test(s)).map(s => <div key={s}>{s}</div>)}
                  {Object.entries(row.breakdown ?? {})
                    .map(([key, value]) => `${weightLabels[key] ?? key} ${String(value)}`).join('；') || '—'}
                </span>
              ) },
          ]}
        />
        {rejected.length > 0 && (
          <Table
            size="small"
            rowKey={(row, index) => `${row.code}-${index}`}
            pagination={false}
            dataSource={rejected}
            style={{ marginTop: 8 }}
            columns={[
              { title: '不可用库位', dataIndex: 'code', width: 190 },
              { title: '原因', dataIndex: 'reasons',
                render: (value?: string[]) => (value ?? []).join('；') || '—' },
            ]}
          />
        )}
        <Typography.Paragraph type="secondary" style={{ fontSize: 12, marginTop: 8 }}>
          推荐来自上架策略的确定性评分；本页面不会自动创建上架任务。
        </Typography.Paragraph>
      </Card>
    </Space>
  );
}

/** `CAP-RES-013` answers `{ candidates: [{ location_id, code, score, breakdown }] }`. */
interface Candi {
  location_id?: number;
  code?: string;
  location_code?: string;
  score?: number | string;
  explanation?: string[];
  breakdown?: Record<string, unknown>;
  pick_sequence?: number | null;
}

interface Rejected {
  code?: string;
  reasons?: string[];
}

type ClassRow = { params: {a_threshold:number;b_threshold:number}; id: number; sku: string; period: string[]; manual_class: string | null };
function AbcPanel() {
  const { scope, owners, canAll } = useSession();
  const [selected, setSelected] = useState<number | null>(null);
  const owner = selected ?? scope.ownerId ?? owners[0]?.id;
  const area = { warehouse_id: scope.warehouseId, owner_id: owner };
  const write = canAll(['stock.read', 'strategy.manage']);
  const result = useCapabilityRead<{ rows: ClassRow[] }>('CAP-ANA-001',
    owner && scope.warehouseId ? { action: 'list', ...area } : null);
  if (!scope.warehouseId) return <Alert type="info" message="请选择仓库。" />;
  return (
    <Card size="small" title="ABC 分类与周转分析">
      <Space wrap style={{ marginBottom: 12 }}>
        <Select aria-label="分类货主" placeholder="选择货主" value={owner}
          options={owners.map(o => ({ value: o.id, label: o.code + ' · ' + o.name }))}
          onChange={setSelected} />
        {write && owner && <OperationForm key={owner}
          capabilityId="CAP-ANA-002" title="计算 ABC 分类" buttonLabel="计算"
          description="以实际发运或已过账拣货为准，无历史的物料不自动分级。重算保留人工分级。"
          base={{ action: 'compute', ...area }}
          payload={({a_threshold,b_threshold,...v}) => ({...v,params:{a_threshold,b_threshold}})}
          fields={[
            { name: 'period_start', label: '期间开始', rules: [{ required: true }],
              render: () => <Input placeholder="年-月-日" /> },
            { name: 'period_end', label: '期间结束', rules: [{ required: true }],
              render: () => <Input placeholder="年-月-日" /> },
            { name: 'basis', label: '依据', initialValue: 'shipped_qty',
              render: () => <Select options={[{ value: 'shipped_qty', label: '出库数量' },
                { value: 'pick_frequency', label: '拣货次数' }]} /> },
            { name:'a_threshold', label:'A 类累计占比上界', initialValue:0.8, render:()=> <InputNumber min={0.001} max={0.999} step={0.01}/> },
            { name:'b_threshold', label:'B 类累计占比上界（须大于 A）', initialValue:0.95, render:()=> <InputNumber min={0.001} max={1} step={0.01}/> },
          ]} onDone={() => void result.reload()} />}
      </Space>
      {result.error && <Alert type="warning" showIcon message={result.error} />}
      <Table<ClassRow> size="small" rowKey="id" loading={result.loading}
        dataSource={result.loading ? [] : result.data?.rows ?? []} columns={[
          { title: '物料', dataIndex: 'sku' },
          { title: '期间', render: (_, row) => row.period.join(' 至 ') },
          { title: '依据', dataIndex: 'basis', render: value => value === 'shipped_qty' ? '出库数量' : '拣货次数' },
          { title: '指标值', dataIndex: 'metric_value' },
          { title: '占比', dataIndex: 'share' },
          { title: '累计占比', dataIndex: 'cumulative_share' },
          { title:'分界 A / B', render:(_,r) => r.params ? r.params.a_threshold+' / '+r.params.b_threshold : '未记录' },
          { title: '自动分类', dataIndex: 'auto_class', render: v => <Tag>{v}</Tag> },
          { title: '人工分类', render: (_, row) => <Space>
            {row.manual_class === 'UNCLASSIFIED' ? '未分级' : row.manual_class ?? '跟随自动'}
            {owner && write && <OperationForm key={String(row.manual_class)} capabilityId="CAP-ANA-002"
              buttonLabel="调整" title="调整人工分级" description={row.sku + ' · ' + row.period.join(' 至 ')}
              fields={[{ name: 'choice', label: '人工分级', initialValue: row.manual_class ?? 'auto',
                render: () => <Select options={['auto', 'A', 'B', 'C', 'UNCLASSIFIED'].map(v =>
                  ({ value: v, label: v === 'auto' ? '跟随自动' : v === 'UNCLASSIFIED' ? '未分级' : v }))} /> }]}
              payload={({ choice }) => ({ action: 'set_manual_class', ...area, abc_id: row.id,
                expected_manual_class: row.manual_class, manual_class: choice === 'auto' ? null : choice })}
              onDone={() => void result.reload()} />}
          </Space> },
        ]} />
    </Card>
  );
}

function WavePanel() {
  const { scope } = useSession();
  const [waveNo, setWaveNo] = useState('');
  const [waveOwnerId, setWaveOwnerId] = useState<number | null>(null);
  // Wave-scoped actions address the wave by id; the id comes from the create response.
  const [waveId, setWaveId] = useState<number | null>(null);
  // A wave is addressed by id, so the follow-up reads and actions need the id the create returned.
  const zones = useCapabilityRead<Record<string, unknown>>(
    'CAP-OUT-014', waveId ? { action: 'zone_tasks', wave_id: waveId } : null);
  const progress = useCapabilityRead<Record<string, unknown>>(
    'CAP-OUT-014', waveId ? { action: 'progress', wave_id: waveId } : null);
  return (
    <Space direction="vertical" style={{ width: '100%' }} size={12}>
      <Card size="small" title="波次生成与分区拣选"
        extra={(
          <OperationForm
            capabilityId="CAP-OUT-014"
            title="创建波次"
            buttonLabel="创建波次"
            buttonProps={{ size: 'small', type: 'primary' }}
            base={{ action: 'create', warehouse_id: scope.warehouseId ?? undefined }}
            description="波次是组织方式：它把需求单编组并生成分区任务，不会改动库存。"

            fields={[
              { name: 'wave_no', label: '波次号', rules: [{ required: true, message: '需要波次号' }] },
              { name: 'owner_id', label: '货主', initialValue: scope.ownerId ?? undefined,
                rules: [{ required: true, message: '需要货主' }],
                render: () => <ObjectPicker kind="owner" /> },
            ]}
            payload={(values) => {
              // remember who owns this wave: the follow-up actions must name the same owner
              setWaveOwnerId(Number(values.owner_id));
              return { action: 'create',
                warehouse_id: scope.warehouseId ?? undefined,
                owner_id: Number(values.owner_id), wave_no: String(values.wave_no) };
            }}
            onDone={(result) => {
              const created = result as { wave?: { id?: number; wave_no?: string } };
              if (created?.wave?.id) setWaveId(created.wave.id);
              if (created?.wave?.wave_no) setWaveNo(created.wave.wave_no);
            }}
          />
        )}>
        <Space wrap>
          <Input size="small" placeholder="波次号" value={waveNo}
            onChange={(event) => setWaveNo(event.target.value)} style={{ width: 180 }} />
          {waveId ? <Tag color="blue">{`当前波次 ${waveNo} · id=${waveId}`}</Tag>
            : <Tag>尚未创建波次</Tag>}
          <OperationForm
            capabilityId="CAP-OUT-014"
            title="自动分组"
            buttonLabel="自动分组"
            buttonProps={{ size: 'small' }}
            base={{ action: 'auto_group',
              warehouse_id: scope.warehouseId ?? undefined,
              owner_id: scope.ownerId ?? undefined }}
            payload={(values) => ({ action: 'auto_group',
              // 自动分组本身就是建波次：要的是新波次号，不是已经在手的那个号
              wave_no: String(values.wave_no),
              warehouse_id: scope.warehouseId ?? undefined,
              owner_id: waveOwnerId ?? scope.ownerId ?? undefined })}
            description="自动分组只在同仓同货主且未发货的需求单内进行，有数量上限；它会用新波次号建波次。"
            fields={[{ name: 'wave_no', label: '新波次号',
              rules: [{ required: true, message: '需要新波次号' }] }]}
            onDone={() => void progress.reload()}
          />
          <OperationForm
            capabilityId="CAP-OUT-014"
            title="加入需求单"
            buttonLabel="加入需求单"
            buttonProps={{ size: 'small' }}
            base={{ action: 'add_orders' }}
            payload={(values) => ({ action: 'add_orders', wave_id: waveId,
              order_ids: values.order_id ? [Number(values.order_id)] : [] })}
            description="波次释放前必须有需求单：这里只建立编组关系，不动库存。"
            fields={[{ name: 'order_id', label: '需求单',
              rules: [{ required: true, message: '选择要编入的需求单' }],
              render: () => <ObjectPicker kind="outbound" warehouseId={scope.warehouseId} ownerId={scope.ownerId} /> }]}
            onDone={() => void progress.reload()}
          />
          <OperationForm
            capabilityId="CAP-OUT-014"
            title="生成分区任务"
            buttonLabel="生成分区任务"
            buttonProps={{ size: 'small' }}
            base={{ action: 'generate_zone_tasks',
              warehouse_id: scope.warehouseId ?? undefined,
              owner_id: scope.ownerId ?? undefined }}
            payload={(values) => ({ action: 'generate_zone_tasks', wave_id: waveId,
              wave_no: waveNo || undefined, warehouse_id: scope.warehouseId ?? undefined,
              // the wave's own owner, not the console scope: they are not necessarily the same
              owner_id: waveOwnerId ?? scope.ownerId ?? undefined, ...values })}
            fields={[]}
            onDone={() => void zones.reload()}
          />
          <OperationForm
            capabilityId="CAP-OUT-014"
            title="释放波次"
            buttonLabel="释放"
            buttonProps={{ size: 'small' }}
            base={{ action: 'release',
              warehouse_id: scope.warehouseId ?? undefined,
              owner_id: scope.ownerId ?? undefined }}
            payload={(values) => ({ action: 'release', wave_id: waveId,
              wave_no: waveNo || undefined, warehouse_id: scope.warehouseId ?? undefined,
              // the wave's own owner, not the console scope: they are not necessarily the same
              owner_id: waveOwnerId ?? scope.ownerId ?? undefined,
              // 释放会把货预占到暂存位：没有暂存位就没有可执行的释放
              staging_location_id: Number(values.staging_location_id) })}
            fields={[{ name: 'staging_location_id', label: '暂存库位',
              rules: [{ required: true, message: '需要暂存库位' }],
              render: () => <ObjectPicker kind="location" /> }]}
            onDone={() => void progress.reload()}
          />
        </Space>
        {progress.error && <Alert type="warning" showIcon message={progress.error} />}
        {progress.data && <WaveProgress data={progress.data} />}
        {zones.error && <Alert type="warning" showIcon message={zones.error} />}
      </Card>
    </Space>
  );
}

function LayoutPanel() {
  const { scope } = useSession();
  // 优化按货主进行：货主决定"谁的货该挪到哪里"，因此面板必须先确定一个货主
  const [ownerId, setOwnerId] = useState<number | null>(scope.ownerId ?? null);
  const analysis = useCapabilityRead<Record<string, unknown>>(
    'CAP-RES-014', scope.warehouseId && ownerId
      ? { action: 'analyze', warehouse_id: scope.warehouseId, owner_id: ownerId }
      : null);
  const tasks = useCapabilityRead<Record<string, unknown>[]>(
    'CAP-RES-014', { action: 'list_tasks', warehouse_id: scope.warehouseId ?? undefined },
    (result) => (Array.isArray(result) ? result as Record<string, unknown>[]
      : ((result as { tasks?: Record<string, unknown>[] }).tasks ?? [])));
  return (
    <Space direction="vertical" style={{ width: '100%' }} size={12}>
      <Card size="small" title="库位优化：现状与建议"
        extra={(
          <Space>
            <Button size="small" onClick={() => void analysis.reload()}>重新分析</Button>
            <OperationForm
              capabilityId="CAP-RES-014"
              title="生成优化计划"
              buttonLabel="生成计划"
              buttonProps={{ size: 'small' }}
              base={{ action: 'plan', warehouse_id: scope.warehouseId ?? undefined,
                owner_id: ownerId ?? undefined }}
              description="计划只是建议；应用会生成真实任务，仍需按守恒移库逐条过账。"
              payload={(values) => {
                if (values.owner_id) setOwnerId(Number(values.owner_id));
                return { action: 'plan', warehouse_id: scope.warehouseId ?? undefined,
                  owner_id: Number(values.owner_id) };
              }}
              fields={[{ name: 'owner_id', label: '货主', initialValue: scope.ownerId ?? undefined,
                rules: [{ required: true, message: '需要货主' }],
                render: () => <ObjectPicker kind="owner" /> }]}
              onDone={() => void analysis.reload()}
            />
            <OperationForm
              capabilityId="CAP-RES-014"
              title="应用优化计划"
              buttonLabel="应用（生成任务）"
              buttonProps={{ size: 'small', type: 'primary' }}
              base={{ action: 'apply', warehouse_id: scope.warehouseId ?? undefined,
                owner_id: ownerId ?? undefined }}
              description="应用会创建任务；库存不会因此移动。"
              payload={() => ({ action: 'apply', warehouse_id: scope.warehouseId ?? undefined,
                owner_id: ownerId })}
              fields={[]}
              onDone={() => void tasks.reload()}
            />
          </Space>
        )}>
        {analysis.error && <Alert type="warning" showIcon message={analysis.error} />}
        {analysis.data
          ? <OptimisationFindings data={analysis.data} />
          : <Typography.Text type="secondary">尚未运行分析。</Typography.Text>}
      </Card>
      <Card size="small" title="优化任务跟踪">
        <Table
          size="small"
          rowKey={(row) => String(row.id ?? row.task_no)}
          pagination={false}
          dataSource={tasks.data ?? []}
          columns={[
            { title: '任务', dataIndex: 'task_no', width: 180 },
            { title: '状态', dataIndex: 'state', width: 110,
              render: (value: string) => <StatusTag state={value} /> },
            { title: '库位', dataIndex: 'to_location_id', width: 110 },
          ]}
        />
      </Card>
    </Space>
  );
}

/** Wave progress as rows: a JSON blob is not an operations screen. */
function WaveProgress({ data }: { data: Record<string, unknown> }) {
  const orders = (data.orders as { order_no?: string; state?: string }[] | undefined) ?? [];
  const zones = (data.zones as { zone?: string; tasks?: number; done?: number }[] | undefined) ?? [];
  const summary = [
    ['波次', String(data.wave_no ?? '—')],
    ['状态', String(data.state ?? '—')],
    ['需求单', String(data.order_count ?? orders.length)],
    ['已释放', data.released_at ? String(data.released_at).slice(0, 19) : '—'],
  ];
  return (
    <Space direction="vertical" style={{ width: '100%' }} size={8}>
      <Space wrap size={16}>
        {summary.map(([label, value]) => (
          <Typography.Text key={label}>
            <Typography.Text type="secondary">{label}：</Typography.Text>{value}
          </Typography.Text>
        ))}
      </Space>
      {orders.length > 0 && (
        <Table size="small" rowKey={(row) => String(row.order_no)}
          pagination={false} dataSource={orders}
          columns={[
            { title: '需求单', dataIndex: 'order_no', width: 180 },
            { title: '状态', dataIndex: 'state', width: 130,
              render: (value?: string) => <StatusTag state={value} /> },
          ]} />
      )}
      {zones.length > 0 && (
        <Table size="small" rowKey={(row) => String(row.zone)} pagination={false}
          dataSource={zones}
          columns={[
            { title: '分区', dataIndex: 'zone', width: 140 },
            { title: '任务数', dataIndex: 'tasks', width: 100 },
            { title: '已完成', dataIndex: 'done', width: 100 },
          ]} />
      )}
    </Space>
  );
}

/** Optimisation findings as rows with their reasons. */
function OptimisationFindings({ data }: { data: Record<string, unknown> }) {
  const findings = (data.findings as { kind?: string; detail?: string; location_code?: string }[]
    ?? []);
  const moves = (data.moves as { from_code?: string; to_code?: string; reason?: string }[] ?? []);
  return (
    <Space direction="vertical" style={{ width: '100%' }} size={8}>
      <Space wrap size={16}>
        <Typography.Text><Typography.Text type="secondary">问题：</Typography.Text>
          {findings.length}</Typography.Text>
        <Typography.Text><Typography.Text type="secondary">建议移动：</Typography.Text>
          {moves.length}</Typography.Text>
        <Typography.Text><Typography.Text type="secondary">影响库位：</Typography.Text>
          {String(data.affected_locations ?? '—')}</Typography.Text>
      </Space>
      {findings.length > 0 && (
        <Table size="small" rowKey={(row, index) => `${row.kind}-${index}`} pagination={false}
          dataSource={findings}
          columns={[
            { title: '类型', dataIndex: 'kind', width: 160 },
            { title: '库位', dataIndex: 'location_code', width: 150 },
            { title: '说明', dataIndex: 'detail' },
          ]} />
      )}
      {moves.length > 0 && (
        <Table size="small" rowKey={(row, index) => `${row.from_code}-${index}`} pagination={false}
          dataSource={moves}
          columns={[
            { title: '从', dataIndex: 'from_code', width: 150 },
            { title: '到', dataIndex: 'to_code', width: 150 },
            { title: '原因', dataIndex: 'reason' },
          ]} />
      )}
    </Space>
  );
}
