/**
 * Inventory console (P0006.3 §6).
 *
 * Four things an operator must be able to tell apart, and this screen keeps them apart:
 *
 * - **on hand** - what exists at a location;
 * - **reserved / held / in-transit protected** - what exists but may not be allocated;
 * - **allocatable** - the engine's own answer (`INV-014`), never recomputed here;
 * - **quality status** - quarantined stock is stock, but not available stock.
 *
 * The protection and reconciliation tabs only *request* work: freezes, quality conversions and
 * reconciliation applies all go through their capabilities, and a dry run never writes.
 */
import { Alert, Badge, Button, Card, Input, Select, Space, Table, Tabs, Tag,
  Typography } from 'antd';
import { useEffect, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { Page } from '../../components/Page';
import { usePageBusinessContext } from '../../copilot/page-context';
import { StatusTag, stateLabel } from '../../components/StatusTag';
import { Quantity } from '../../components/Quantity';
import { ObjectPicker } from '../../components/console/ObjectPicker';
import { IdentityPicker } from '../../components/console/IdentityPicker';
import { FactsTable } from '../../components/console/FactsTable';
import { OperationForm } from '../../components/console/OperationForm';
import { useCapabilityRead } from '../../components/console/useCapabilityRead';
import { useConsoleQuery } from '../../components/console/useConsoleQuery';
import { useSession } from '../../app/session-context';
import { ReportIncident } from './IncidentsPage';
import { LotTrace } from './LotTrace';
import { allocationReason, lifeText } from './shelfLife';
import { loadStock, type StockRow } from '../../api/console';

const QUALITY = ['AVAILABLE', 'QUARANTINE', 'BLOCKED', 'SCRAP'];

export function InventoryPage() {
  const [tab, setTab] = useState('stock');
  const { scope } = useSession();
  usePageBusinessContext({ module: `inventory:${tab}`, warehouseId: scope.warehouseId,
    ownerId: scope.ownerId });
  return (
    <Page
      title="库存管理"
      breadcrumb={['仓储作业', '库存']}
      description="在手、预占、冻结与可分配是四个不同的数；可分配量由系统按库存规则计算。"
    >
      <Tabs
        activeKey={tab}
        onChange={setTab}
        items={[
          { key: 'stock', label: '库存查询', children: <StockWorkbench /> },
          { key: 'lot', label: '批次追溯', children: <LotTrace /> },
          { key: 'hu', label: '容器与载具', children: <HuWorkbench /> },
          { key: 'protection', label: '库存保护', children: <ProtectionWorkbench /> },
          { key: 'reconcile', label: '对账与诊断', children: <ReconcileWorkbench /> },
        ]}
      />
    </Page>
  );
}

function StockWorkbench() {
  const { scope } = useSession();
  const [params] = useSearchParams();
  const [quality, setQuality] = useState<string[]>([]);
  const [productId, setProductId] = useState<number | null>(null);
  const [lotCode, setLotCode] = useState('');
  const [serial, setSerial] = useState('');
  const [huCode, setHuCode] = useState(params.get('hu_code') ?? '');

  const query = useConsoleQuery(
    (token, filters) => loadStock(token, { ...filters, owner_id: scope.ownerId ?? undefined }),
    { initial: { hu_code: params.get('hu_code') ?? undefined,
      location_id: params.get('location_id')
        ? Number(params.get('location_id')) : undefined }, pageSize: 50 },
  );
  useEffect(() => {
    const linked = params.get('hu_code');
    if (linked) setHuCode(linked);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [params.get('hu_code')]);
  const applyStock = (changes: Record<string, unknown> = {}) => query.apply({
    product_id: productId ?? undefined, quality_status: quality.length ? quality : undefined,
    lot_code: lotCode.trim() || undefined, serial_no: serial.trim() || undefined,
    hu_code: huCode.trim() || undefined, ...changes,
  });
  const data = query.rows as { rows?: StockRow[]; range_on_hand_by_uom?: { uom: string; qty: string }[] };

  return (
    <Card
      size="small"
      title="库存余额"
      extra={(
        <Space wrap>
          <ObjectPicker kind="product" ownerId={scope.ownerId} placeholder="物料"
            onChange={(value) => {
              setProductId(value);
              applyStock({ product_id: value ?? undefined });
            }} />
          <Input size="small" placeholder="批次" style={{ width: 120 }}
            value={lotCode} onChange={(event) => setLotCode(event.target.value)}
            onBlur={() => applyStock()} onPressEnter={() => applyStock()}
          />
          <Input size="small" placeholder="序列号" style={{ width: 140 }}
            value={serial} onChange={event => setSerial(event.target.value)}
            onBlur={() => applyStock()} onPressEnter={() => applyStock()}
          />
          <Input id="stock-hu-code" size="small" placeholder="HU 编码" style={{ width: 140 }}
            value={huCode} onChange={(event) => setHuCode(event.target.value)}
            onBlur={() => applyStock()} onPressEnter={() => applyStock()}
          />
          <Button size="small" onClick={() => void query.reload()}>刷新</Button>
        </Space>
      )}
    >
      <Space size={4} wrap style={{ marginBottom: 8 }}>
        <Typography.Text type="secondary" style={{ fontSize: 12 }}>质量状态：</Typography.Text>
        {QUALITY.map((value) => (
          <Tag.CheckableTag key={value} checked={quality.includes(value)}
            onChange={(checked) => {
              const next = checked ? [...quality, value] : quality.filter((item) => item !== value);
              setQuality(next);
              applyStock({ quality_status: next.length ? next : undefined });
            }}>
            {stateLabel(value)}
          </Tag.CheckableTag>
        ))}
      </Space>
      {query.error && <Alert type="error" showIcon message={query.error} />}
      <Table<StockRow> scroll={{ x: 2110 }}
        size="small"
        rowKey={(row) => `${row.identity_id}-${row.location_id}`}
        loading={query.loading}
        dataSource={data?.rows ?? []}
        pagination={{
          current: query.page + 1,
          pageSize: query.pageSize,
          total: query.total,
          showSizeChanger: false,
          showTotal: (count) => `共 ${count} 条（已按筛选条件统计）`,
          onChange: (page) => query.setPage(page - 1),
        }}
        columns={[
          { title: '物料 / 货主', width: 150, fixed: 'left', render: (_, row) => (
            <div>{row.sku ?? '未知物料'}<div><Typography.Text type="secondary">{row.owner_code}</Typography.Text></div></div>
          ) },
          { title: '库位 / 库区', width: 155, render: (_, row) => (
            <div>{row.location_code}<div><Typography.Text type="secondary">{row.zone_code}</Typography.Text></div></div>
          ) },
          { title: '批次 / 供应商批次', width: 149, render: (_, row) => (
            <div>{row.lot_code ?? '—'}<div><Typography.Text type="secondary">{row.supplier_lot}</Typography.Text></div></div>
          ) },
          { title: '有效期截止日', width: 145, render: (_, row) => row.lot_code ? (
            <div title={'仓库业务日 ' + row.business_date}>
              {row.expiry_date}
              <div><Tag color={row.lot_reason ? 'red' : row.remaining_days === 0 ? 'orange' : undefined}>
                {lifeText(row.remaining_days)}
              </Tag></div>
              {row.lot_reason && row.lot_reason !== 'lot_expired' && allocationReason(row.lot_reason)}
            </div>
          ) : '—' },
          { title: '在手', width: 120,
            render: (_: unknown, row) => <Quantity value={row.on_hand} uom={row.uom} /> },
          { title: '可分配', width: 120,
            render: (_: unknown, row) => (
              <span>
                <Quantity value={row.allocatable} uom={row.uom} />
                {row.allocatable_reason && (
                  <Typography.Text type="secondary" style={{ fontSize: 11, display: 'block' }}>
                    {allocationReason(row.allocatable_reason)}
                  </Typography.Text>
                )}
              </span>
            ) },
          { title: '质量', dataIndex: 'quality_status', width: 110,
            render: (value: string | null) => (
              <StatusTag state={value} />
            ) },
          { title: '预占', width: 110,
            render: (_: unknown, row) => <Quantity value={row.reserved} uom={row.uom} /> },
          { title: '冻结', width: 110,
            render: (_: unknown, row) => <Quantity value={row.held} uom={row.uom} /> },
          { title: '在途保护', width: 110,
            render: (_: unknown, row) => <Quantity value={row.protected_free} uom={row.uom} /> },
          { title: '序列号', dataIndex: 'serial_no', width: 130,
            render: (value: string | null) => value ?? '—' },
          { title: 'HU', dataIndex: 'hu_code', width: 130,
            render: (value: string | null) => value ?? '散货' },
          { title: '生产日期', dataIndex: 'manufactured_on', width: 115, render: value => value ?? '—' },
          { title: '本次连续入位', width: 155, dataIndex: 'entered_at',
            render: value => value ? new Date(value).toLocaleString() : '历史不足' },
          { title: '仓内其他库位', dataIndex: 'other_locations', width: 90,
            render: (value: number) => value > 0 ? <Badge count={value} color="blue" /> : '—' },
          { title: '异常', width: 105, fixed: 'right', render: (_, row) =>
            <ReportIncident row={row} done={query.reload} /> },
        ]}
      />
      {data?.range_on_hand_by_uom && (
        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
          本范围内在手合计（按单位分别统计）：{data.range_on_hand_by_uom
            .map((item) => `${item.qty} ${item.uom}`).join(' · ')}
        </Typography.Text>
      )}
    </Card>
  );
}

function HuWorkbench() {
  const { can, scope, token } = useSession();
  const [huCode, setHuCode] = useState('');
  const [selected, setSelected] = useState<number | null>(null);
  // `CAP-HU-007` returns the container's **contents** (`items`); its own facts come from the
  // picker row, so the panel never invents a header the server did not send.
  const [huRow, setHuRow] = useState<{ id: number; code: string; status?: string;
    location_id?: number | null; hu_type_code?: string; parent_hu_id?: number | null } | null>(null);
  const { data, error, reload } = useCapabilityRead<{
    items?: { identity_id: number; product_id: number; qty: string; uom: string;
      quality_status: string; lot_code: string | null }[];
  }>('CAP-HU-007', selected ? { hu_code: huCode, include_nested: true } : null);

  useEffect(() => {
    if (!selected || !huCode) return;
    void (async () => {
      const { invokeRead } = await import('../../api/commands');
      const envelope = await invokeRead<{ rows: typeof huRow[] }>(token, 'CAP-WEB-008',
        { kind: 'hu', search: huCode, limit: 5 }).catch(() => null);
      const found = envelope?.result.rows?.find((row) => row?.code === huCode) ?? null;
      setHuRow(found);
    })();
  }, [selected, huCode, token]);

  return (
    <Card size="small" title="容器（HU）内容与位置">
      <Space wrap style={{ marginBottom: 8 }}>
        <Input id="hu-code" size="small" placeholder="HU 编码" style={{ width: 200 }}
          value={huCode} onChange={(event) => setHuCode(event.target.value)} />
        <Button size="small" type="primary" onClick={() => setSelected(Date.now())}>
          查询内容
        </Button>
        {can('hu.write') && (
          <OperationForm
            capabilityId="CAP-WEB-016"
            title="创建容器"
            buttonLabel="创建容器"
            buttonProps={{ size: 'small' }}
            fields={[
              { name: 'code', label: '容器编码', rules: [{ required: true, message: '需要编码' }] },
              { name: 'owner_id', label: '货主', rules: [{ required: true, message: '选择货主' }],
                render: () => <ObjectPicker kind="owner" /> },
              { name: 'hu_type', label: '容器类型', initialValue: 'pallet',
                render: () => <HuTypeSelect /> },
            ]}
            payload={(values) => ({ action: 'create', ...values,
              warehouse_id: scope.warehouseId ?? undefined })}
            onDone={() => void reload()}
          />
        )}
      </Space>
      {error && <Alert type="warning" showIcon message={error} />}
      {data && (
        <>
          <Space wrap style={{ marginBottom: 8 }}>
            <Tag color="blue">{huRow?.code ?? huCode}</Tag>
            {huRow?.status && <StatusTag state={huRow.status} />}
            <Typography.Text type="secondary">类型 {huRow?.hu_type_code ?? '—'}</Typography.Text>
            <Typography.Text type="secondary">库位 {huRow?.location_id ?? '—'}</Typography.Text>
            {huRow?.parent_hu_id && (
              <Typography.Text type="secondary">上级容器 {huRow.parent_hu_id}</Typography.Text>
            )}
            <Typography.Text type="secondary">内容行 {data.items?.length ?? 0}</Typography.Text>
          </Space>
          <Table
            size="small"
            rowKey="identity_id"
            pagination={false}
            dataSource={data.items ?? []}
            columns={[
              { title: '库存身份', dataIndex: 'identity_id', width: 100 },
              { title: '物料', dataIndex: 'product_id', width: 180 },
              { title: '数量', width: 130,
                render: (_: unknown, row) => <Quantity value={row.qty} uom={row.uom} /> },
              { title: '质量', dataIndex: 'quality_status', width: 120,
                render: (value: string | null) => <StatusTag state={value} /> },
              { title: '批次', dataIndex: 'lot_code', width: 120,
                render: (value: string | null) => value ?? '—' },
            ]}
          />
          {can('hu.write') && <HuOperations huCode={huRow?.code ?? huCode}
            huId={huRow?.id ?? 0}
            onChanged={() => void reload()} />}
        </>
      )}
    </Card>
  );
}

/** Container types come from master data: only an active type can receive load. */
function HuTypeSelect({ value, onChange }: {
  value?: string; onChange?: (value: string) => void;
}) {
  const { data } = useCapabilityRead<Record<string, unknown>[]>(
    'CAP-HU-008', { action: 'list' },
    // CAP-HU-008 answers `hu_types`; reading a made-up key left the operator with one hard-coded
    // option, which is how a nesting rule could never be exercised from the screen.
    (result) => (Array.isArray(result) ? result as Record<string, unknown>[]
      : ((result as { hu_types?: Record<string, unknown>[] }).hu_types
        ?? (result as { types?: Record<string, unknown>[] }).types ?? [])));
  const options = (data ?? []).map((row) => ({
    value: String(row.code),
    label: `${row.code}${row.status === 'active' ? '' : `（${row.status}）`}`,
  }));
  // AntD Select, like every other choice in the console: a bare <select> cannot be searched and
  // ignored the form binding.
  return (
    <Select className="hu-type-select" value={value ?? 'pallet'} onChange={onChange}
      showSearch optionFilterProp="label"
      options={options.length ? options : [{ value: 'pallet', label: 'pallet' }]} />
  );
}

function HuOperations({ huCode, huId, onChanged }:
{ huCode: string; huId: number; onChanged: () => void }) {
  const { token } = useSession();
  return (
    <Space wrap style={{ marginTop: 12 }}>
      <OperationForm
        capabilityId="CAP-WEB-016"
        title={`装载（${huCode}）`}
        buttonLabel="装载"
        buttonProps={{ size: 'small' }}
        base={{ action: 'load', hu_id: huId }}
        description="装载是守恒身份转换（散货 → HU）；预占或冻结时会被拒绝。"
        fields={[
          { name: 'location_id', label: '库位', rules: [{ required: true, message: '选择库位' }],
            render: () => <ObjectPicker kind="location" /> },
          { name: 'identity_id', label: '库存身份', rules: [{ required: true, message: '需要身份' }],
            render: () => <IdentityPicker allocatableOnly /> },
          { name: 'qty', label: '数量', rules: [{ required: true, message: '需要数量' }] },
        ]}
        onDone={onChanged}
      />
      <OperationForm
        capabilityId="CAP-WEB-016"
        title={`卸载（${huCode}）`}
        buttonLabel="卸载"
        buttonProps={{ size: 'small' }}
        base={{ action: 'unload', hu_id: huId }}
        fields={[
          { name: 'identity_id', label: '库存身份', rules: [{ required: true, message: '需要身份' }],
            render: () => <IdentityPicker /> },
          { name: 'qty', label: '数量', rules: [{ required: true, message: '需要数量' }] },
        ]}
        onDone={onChanged}
      />
      <OperationForm
        capabilityId="CAP-WEB-016"
        title={`嵌套（${huCode}）`}
        buttonLabel="嵌套"
        buttonProps={{ size: 'small' }}
        base={{ action: 'nest', hu_id: huId }}
        fields={[
          { name: 'parent_hu_id', label: '上级容器', rules: [{ required: true, message: '选择容器' }],
            render: () => <ObjectPicker kind="hu" /> },
        ]}
        onDone={onChanged}
      />
      <OperationForm
        capabilityId="CAP-WEB-016"
        title={`解除嵌套（${huCode}）`}
        buttonLabel="解除嵌套"
        buttonProps={{ size: 'small' }}
        base={{ action: 'unnest', hu_id: huId }}
        fields={[]}
        onDone={onChanged}
      />
      <OperationForm
        capabilityId="CAP-WEB-016"
        title={`拆分（${huCode}）`}
        buttonLabel="拆分"
        buttonProps={{ size: 'small' }}
        base={{ action: 'split', hu_id: huId }}
        description="把一部分内容移到新容器（同库位）；数量守恒，容器身份可追溯。"
        fields={[
          { name: 'new_hu_id', label: '新容器', rules: [{ required: true, message: '选择容器' }],
            render: () => <ObjectPicker kind="hu" /> },
          { name: 'identity_id', label: '库存身份',
            rules: [{ required: true, message: '需要身份' }],
            // 只能拆本容器里的货：否则会去扣另一个身份的账
            render: () => <IdentityPicker huCode={huCode} /> },
          { name: 'qty', label: '数量', rules: [{ required: true, message: '需要数量' }] },
        ]}
        onDone={onChanged}
      />
      <OperationForm
        capabilityId="CAP-WEB-016"
        title={`合并（${huCode}）`}
        buttonLabel="合并"
        buttonProps={{ size: 'small' }}
        base={{ action: 'merge', target_hu_id: huId }}
        description="把源容器的全部内容并入本容器；源容器保留但清空。"
        fields={[
          { name: 'source_hu_ids', label: '源容器',
            rules: [{ required: true, message: '选择源容器' }],
            help: '只合并一个源容器时直接选择；多个源容器请输入逗号分隔的编号。',
            render: () => <ObjectPicker kind="hu" /> },
        ]}
        payload={(values) => ({ action: 'merge', target_hu_id: huId,
          source_hu_ids: [Number(values.source_hu_ids)] })}
        onDone={onChanged}
      />
      <OperationForm
        capabilityId="CAP-WEB-016"
        title={`换装（${huCode}）`}
        buttonLabel="换装"
        buttonProps={{ size: 'small' }}
        base={{ action: 'repack', hu_id: huId }}
        description="把内容换到另一个容器（箱→托）；数量不变，容器改变。"
        fields={[
          { name: 'to_hu_id', label: '目标容器', rules: [{ required: true, message: '选择容器' }],
            render: () => <ObjectPicker kind="hu" /> },
          { name: 'identity_id', label: '库存身份',
            rules: [{ required: true, message: '需要身份' }],
            // 只能拆本容器里的货：否则会去扣另一个身份的账
            render: () => <IdentityPicker huCode={huCode} /> },
          { name: 'qty', label: '数量', rules: [{ required: true, message: '需要数量' }] },
        ]}
        onDone={onChanged}
      />
      <OperationForm
        capabilityId="CAP-RES-010"
        title={`容器物理属性（${huCode}）`}
        buttonLabel="物理属性"
        buttonProps={{ size: 'small' }}
        base={{ action: 'set_hu_physical', hu_code: huCode }}
        description="自重 / 净重 / 尺寸是装载到有承重上限库位的前提：重量未知时不允许装载。"
        fields={[
          { name: 'tare_weight_kg', label: '自重（kg）', initialValue: '20' },
          { name: 'net_weight_kg', label: '净重（kg）', initialValue: '1' },
          { name: 'length_cm', label: '长（cm）', initialValue: '60' },
          { name: 'width_cm', label: '宽（cm）', initialValue: '40' },
          { name: 'height_cm', label: '高（cm）', initialValue: '15' },
        ]}
        payload={(values) => ({ action: 'set_hu_physical', hu_code: huCode,
          tare_weight_kg: String(values.tare_weight_kg),
          net_weight_kg: String(values.net_weight_kg),
          length_cm: String(values.length_cm), width_cm: String(values.width_cm),
          height_cm: String(values.height_cm) })}
        onDone={onChanged}
      />
      <OperationForm
        capabilityId="CAP-HU-008"
        title="容器类型可容纳内容（嵌套规则）"
        buttonLabel="容器类型"
        buttonProps={{ size: 'small' }}
        base={{ action: 'update' }}
        description="「可容纳」是主数据规则：空的列表表示该类型不嵌套任何容器。要嵌套托盘，需在这里声明。"
        fields={[
          { name: 'code', label: '类型代码', initialValue: 'stillage',
            rules: [{ required: true, message: '需要类型' }] },
          { name: 'can_hold', label: '可容纳类型（逗号分隔）', initialValue: 'pallet' },
        ]}
        payload={async (values) => {
          const canHold = String(values.can_hold || '').split(',')
            .map((item) => item.trim()).filter(Boolean);
          // Nesting is a shared behaviour fact: preview it against the containers that exist
          // now, and carry the digest into the write (P0007 review §1).
          const { describeMasterData, previewImpact } = await import('../../api/config');
          const found = await describeMasterData(token, 'hu_type', String(values.code));
          const huType = found.result.row;
          const impact = await previewImpact(token, 'hu_type', Number(huType.id),
            { can_hold: canHold });
          if (!impact.result.allowed) {
            throw new Error(impact.result.blockers.map((item) => item.detail).join('；'));
          }
          return { action: 'update', code: values.code, can_hold: canHold,
            impact_digest: impact.result.digest };
        }}
        onDone={onChanged}
      />
      <OperationForm
        capabilityId="CAP-HU-009"
        title={`绑定载具（${huCode}）`}
        buttonLabel="绑定载具"
        buttonProps={{ size: 'small' }}
        base={{ action: 'bind', hu_code: huCode }}
        fields={[{ name: 'carrier_code', label: '载具编码',
          rules: [{ required: true, message: '需要载具' }] }]}
        onDone={onChanged}
      />
    </Space>
  );
}

function ProtectionWorkbench() {
  const { can } = useSession();
  const { data, error, reload } = useCapabilityRead<Record<string, unknown>[]>(
    'CAP-IE-002', { action: 'list' },
    (result) => (Array.isArray(result) ? result as Record<string, unknown>[]
      : ((result as { holds?: Record<string, unknown>[] }).holds ?? [])),
  );
  return (
    <Card size="small" title="库存冻结（剩余数量为准）"
      extra={can('count.write') ? (
        <Space>
          <OperationForm
            capabilityId="CAP-IE-002"
            title="冻结库存"
            buttonLabel="冻结"
            buttonProps={{ type: 'primary', size: 'small' }}
            base={{ action: 'freeze' }}
            description="冻结按身份 / HU / 库位范围建立真实占用；不会改变在手数量。"
            fields={[
              { name: 'scope', label: '冻结范围', initialValue: 'identity',
                render: () => (
                  <select className="ant-input" defaultValue="identity">
                    <option value="identity">按库存身份</option>
                    <option value="hu">按容器范围</option>
                    <option value="location">按库位范围</option>
                  </select>
                ) },
              { name: 'identity_id', label: '库存身份（按身份时）',
                render: () => <IdentityPicker /> },
              { name: 'hu_id', label: '容器（按 HU 时）',
                render: () => <ObjectPicker kind="hu" /> },
              { name: 'location_id', label: '库位（按库位时）',
                render: () => <ObjectPicker kind="location" /> },
              { name: 'qty', label: '冻结数量', rules: [{ required: true, message: '需要数量' }] },
              { name: 'reason_code', label: '原因代码',
                rules: [{ required: true, message: '需要原因' }] },
              { name: 'responsible', label: '责任人',
                rules: [{ required: true, message: '需要责任人' }] },
            ]}
            onDone={() => void reload()}
          />
          <OperationForm
            capabilityId="CAP-IE-002"
            title="部分或全部解冻"
            buttonLabel="解冻"
            buttonProps={{ size: 'small' }}
            base={{ action: 'release' }}
            fields={[
              { name: 'hold_id', label: '冻结记录', rules: [{ required: true, message: '需要记录' }] },
              { name: 'qty', label: '解冻数量（留空为全部）' },
            ]}
            onDone={() => void reload()}
          />
        </Space>
      ) : null}
    >
      {error && <Alert type="warning" showIcon message={`无法读取冻结记录：${error}`} />}
      <Table
        size="small"
        rowKey={(row) => String(row.id ?? row.hold_id)}
        pagination={false}
        dataSource={data ?? []}
        columns={[
          { title: '记录', dataIndex: 'id', width: 90 },
          { title: '范围', dataIndex: 'scope', width: 100 },
          { title: '库位', dataIndex: 'location_id', width: 110 },
          { title: '身份', dataIndex: 'identity_id', width: 110 },
          { title: '原始数量', dataIndex: 'qty', width: 110 },
          { title: '已释放', dataIndex: 'allocated_qty', width: 110 },
          { title: '剩余', width: 110,
            render: (_: unknown, row) => (
              <Quantity value={String(Number(row.qty ?? 0) - Number(row.allocated_qty ?? 0))}
                uom={String(row.uom ?? '')} />
            ) },
          { title: '原因', dataIndex: 'reason_code', width: 130 },
          { title: '责任人', dataIndex: 'responsible', width: 120 },
          { title: '状态', dataIndex: 'state', width: 100,
            render: (value: string) => <StatusTag state={value} /> },
        ]}
      />
    </Card>
  );
}

function ReconcileWorkbench() {
  const [run, setRun] = useState<Record<string, unknown> | null>(null);
  const { can } = useSession();
  const dryRun = useCapabilityRead<Record<string, unknown>>('CAP-INV-015', null);
  return (
    <Space direction="vertical" style={{ width: '100%' }} size={12}>
      <Card size="small" title="预占重建（dry run）"
        extra={(
          <OperationForm
            capabilityId="CAP-INV-015"
            title="预占重建 dry run"
            buttonLabel="运行 dry run"
            buttonProps={{ size: 'small' }}
            description="dry run 只读：报告差异但不写入任何预占。"
            fields={[{ name: 'threshold', label: '差异阈值', initialValue: '0' }]}
            onDone={(result) => setRun(result as Record<string, unknown>)}
          />
        )}
      >
        <Typography.Paragraph type="secondary" style={{ fontSize: 12 }}>
          预占重建不会自动调整库存：差异需经独立审批后再应用。
        </Typography.Paragraph>
        {dryRun.error && <Alert type="warning" showIcon message={dryRun.error} />}
        {run && <FactsTable data={run} title="最近一次 dry run 结果" />}
      </Card>

      <Card size="small" title="位置不符登记与处置">
        <div className="ffwms-toolbar" style={{ marginBottom: 8 }}>
          <OperationForm
            capabilityId="CAP-INV-012"
            title="扫描位置不符"
            buttonLabel="扫描/检测"
            buttonProps={{ size: 'small' }}
            fields={[]}
            payload={() => ({ action: 'detect' })}
            onDone={() => undefined}
          />
          <Button size="small" onClick={() => void dryRun.reload()}>刷新诊断</Button>
        </div>
        <Alert
          type="info"
          showIcon
          message="诊断结果不会自动触发库存调整"
          description="登记、核实与处置分别是独立动作；受控修复需要走审批。"
        />
      </Card>

      <Card size="small" title="在途库存">
        <InTransitPanel />
      </Card>

      {can('stock.reconcile.apply') && (
        <Card size="small" title="授权重建（高风险）">
          <OperationForm
            capabilityId="CAP-INV-016"
            title="授权应用预占重建"
            buttonLabel="申请并应用重建"
            buttonProps={{ size: 'small', danger: true }}
            description="必须提供已批准的 run_id / digest / mismatch_count，并附带审批令牌。"
            fields={[
              { name: 'warehouse_id', label: '仓库', rules: [{ required: true, message: '需要仓库' }] },
              { name: 'threshold', label: '差异阈值', initialValue: '0' },
              { name: 'reason', label: '原因', rules: [{ required: true, message: '需要原因' }] },
            ]}
            onDone={() => void dryRun.reload()}
          />
        </Card>
      )}
    </Space>
  );
}

function InTransitPanel() {
  const { data, error } = useCapabilityRead<Record<string, unknown>[]>(
    'CAP-INV-011', { action: 'list' },
    (result) => (Array.isArray(result) ? result as Record<string, unknown>[]
      : ((result as { moves?: Record<string, unknown>[] }).moves ?? [])),
  );
  if (error) return <Alert type="warning" showIcon message={`无法读取在途：${error}`} />;
  return (
    <Table
      size="small"
      rowKey={(row) => String(row.id ?? row.task_id)}
      pagination={false}
      dataSource={data ?? []}
      columns={[
        { title: '任务', dataIndex: 'task_id', width: 100 },
        { title: '身份', dataIndex: 'identity_id', width: 100 },
        { title: '数量', dataIndex: 'qty', width: 110 },
        { title: '来源', dataIndex: 'from_location_id', width: 110 },
        { title: '目标', dataIndex: 'to_location_id', width: 110 },
        { title: '状态', dataIndex: 'state', width: 120,
          render: (value: string) => <StatusTag state={value} /> },
      ]}
    />
  );
}
