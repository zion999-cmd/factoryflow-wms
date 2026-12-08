import { Alert, Button, Card, Col, Form, Input, Row, Segmented, Select, Space, Statistic,
  Table, Tag, Tabs, Typography, message } from 'antd';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Layer, Line, Rect, Stage, Text as KonvaText, Group } from 'react-konva';
import { useSession } from '../../app/session-context';
import {
  DesignerLocation, DesignerPlan, DesignerStructure, DxfParsed, LabelRow, Occupancy,
  excelBytes, loadLabels, loadOccupancy, loadStructure, parseDxf, previewDesign, saveDraft,
} from '../../api/designer';
import { useSubmission, type SubmissionOutcome } from '../../api/submission';
import { describeError } from '../../api/errors';
import { Page } from '../../components/Page';
import { EmptyState } from '../../components/EmptyState';
import { StatusTag } from '../../components/StatusTag';
import { Quantity } from '../../components/Quantity';

type Mode = 'design' | 'operations';
type Panel = 'rack' | 'floor' | 'excel' | 'dxf' | 'labels';

const PX_PER_M = 24;          // canvas scale at zoom 1
const DEFAULT_CANVAS = { width: 900, height: 560 };

/** A drawn rectangle as the four corners the boundary contract expects (metres, as strings). */
function bbox(x0: number, y0: number, width: number, depth: number): string[][] {
  const corners: [number, number][] = [[x0, y0], [x0 + width, y0],
    [x0 + width, y0 + depth], [x0, y0 + depth]];
  return corners.map(([x, y]) => [String(x), String(y)]);
}

export function DesignerPage() {
  const { token, can, warehouses, scope } = useSession();
  const submit = useSubmission();

  const warehouseId = scope.warehouseId ?? warehouses[0]?.id ?? null;
  const [structure, setStructure] = useState<DesignerStructure | null>(null);
  const [occupancy, setOccupancy] = useState<Occupancy | null>(null);
  const [mode, setMode] = useState<Mode>('design');
  const [level, setLevel] = useState<number | null>(null);
  const [selected, setSelected] = useState<DesignerLocation | null>(null);
  const [search, setSearch] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [scale, setScale] = useState(1);
  const [offset, setOffset] = useState({ x: 40, y: 40 });
  const [refreshedAt, setRefreshedAt] = useState<string | null>(null);
  const stageRef = useRef<{ getStage: () => { scaleX: (value: number) => void;
    position: (value: { x: number; y: number }) => void } | null } | null>(null);

  const [panel, setPanel] = useState<Panel>('rack');
  const [plan, setPlan] = useState<DesignerPlan | null>(null);
  const [busy, setBusy] = useState(false);
  const [rackForm] = Form.useForm();
  const [floorForm] = Form.useForm();
  const [dxf, setDxf] = useState<DxfParsed | null>(null);
  const [dxfScale, setDxfScale] = useState('1');
  const [hiddenLayers, setHiddenLayers] = useState<string[]>([]);
  const [excelRows, setExcelRows] = useState<Record<string, unknown>[]>([]);
  const [excelPreview, setExcelPreview] = useState<{
    counts: Record<string, number>; conflicts: DesignerPlan['conflicts'];
    applicable: boolean; creates: Record<string, unknown>[]; updates: Record<string, unknown>[];
  } | null>(null);
  const [labels, setLabels] = useState<LabelRow[]>([]);

  const load = useCallback(async () => {
    if (!token || !warehouseId) return;
    setLoading(true);
    setError(null);
    try {
      if (mode === 'design') {
        setStructure(await loadStructure(token, warehouseId, { levelNo: level ?? undefined,
                                                                limit: 2000 }));
      } else {
        const data = await loadOccupancy(token, warehouseId, {
          ownerId: scope.ownerId ?? undefined, limit: 2000 });
        setOccupancy(data);
        setStructure(await loadStructure(token, warehouseId, { limit: 2000 }));
      }
      setRefreshedAt(new Date().toLocaleTimeString());
    } catch (cause) {
      setError(describeError(cause));
    } finally {
      setLoading(false);
    }
  }, [token, warehouseId, mode, level, scope.ownerId]);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    const handler = () => void load();
    window.addEventListener('ffwms:reload', handler);
    return () => window.removeEventListener('ffwms:reload', handler);
  }, [load]);

  const occupancyByCode = useMemo(() => {
    const map = new Map<string, Occupancy['rows'][number]>();
    for (const row of occupancy?.rows ?? []) map.set(row.code, row);
    return map;
  }, [occupancy]);

  const locations = useMemo(() => {
    const rows = structure?.locations ?? [];
    const needle = search.trim().toLowerCase();
    const visible = level === null ? rows : rows.filter((row) => row.level_no === level);
    return needle
      ? visible.filter((row) => row.code.toLowerCase().includes(needle)
        || (row.name ?? '').toLowerCase().includes(needle))
      : visible;
  }, [structure, level, search]);

  const zoneBoundary = structure?.zones.find((zone) => zone.boundary)?.boundary ?? null;

  function report(outcome: SubmissionOutcome, okText: string): boolean {
    if (outcome.kind === 'done') {
      message.success(okText);
      return true;
    }
    if (outcome.kind === 'duplicate') return false;
    if (outcome.kind === 'unknown') {
      setError('提交结果未知（网络中断）。已保留命令引用，请在上方提示条查询后再决定是否重试。');
      return false;
    }
    setError(describeError(outcome.error));
    return false;
  }

  async function runPreview(payload: Record<string, unknown>) {
    if (!token || !warehouseId) return;
    setBusy(true);
    setError(null);
    try {
      setPlan(await previewDesign(token, { warehouse_id: warehouseId, ...payload }));
    } catch (cause) {
      setError(describeError(cause));
    } finally {
      setBusy(false);
    }
  }

  async function runApply(payload: Record<string, unknown>, okText: string) {
    if (!token || !warehouseId) return;
    setBusy(true);
    setError(null);
    const outcome = await submit.write('CAP-DSN-003',
      { warehouse_id: warehouseId, ...payload });
    setBusy(false);
    if (!report(outcome, okText)) return;
    setPlan(null);
    await load();
  }

  async function runExcel(action: 'template' | 'export') {
    if (!token || !warehouseId) return;
    try {
      const { filename, base64 } = await excelBytes(token, warehouseId, action);
      const bytes = Uint8Array.from(atob(base64), (char) => char.charCodeAt(0));
      const url = URL.createObjectURL(new Blob([bytes], {
        type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' }));
      const link = document.createElement('a');
      link.href = url;
      link.download = filename;
      link.click();
      URL.revokeObjectURL(url);
    } catch (cause) {
      setError(describeError(cause));
    }
  }

  async function uploadExcel(file: File) {
    if (!token || !warehouseId) return;
    try {
      // The workbook is parsed by the server: the browser does not re-implement the rules.
      const buffer = new Uint8Array(await file.arrayBuffer());
      const base64 = btoa(String.fromCharCode(...buffer));
      const response = await fetch('/v1/capabilities/CAP-DSN-005', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json',
                   Authorization: `Bearer ${token}` },
        body: JSON.stringify({ payload: { action: 'import_preview',
                                          warehouse_id: warehouseId,
                                          content_base64: base64 } }),
      });
      if (!response.ok) throw new Error(`预览失败（${response.status}）`);
      const body = await response.json() as { result: Record<string, unknown> };
      setExcelPreview(body.result as never);
      setExcelRows(((body.result as { creates?: unknown[] }).creates ?? []) as never);
    } catch (cause) {
      setError(describeError(cause));
    }
  }

  async function uploadDxf(file: File) {
    if (!token || !warehouseId) return;
    try {
      const buffer = new Uint8Array(await file.arrayBuffer());
      let binary = '';
      for (const byte of buffer) binary += String.fromCharCode(byte);
      setDxf(await parseDxf(token, warehouseId, btoa(binary), { save: true,
        name: file.name, scale: dxfScale === '1' ? undefined : dxfScale }));
    } catch (cause) {
      setError(describeError(cause));
    }
  }

  async function loadLabelBatch(codes: string[]) {
    if (!token || !warehouseId) return;
    try {
      setLabels((await loadLabels(token, warehouseId, codes, 1)).labels);
    } catch (cause) {
      setError(describeError(cause));
    }
  }

  if (!can('designer.read')) {
    return (
      <Page title="仓库设计器">
        <Alert type="warning" showIcon
          message="当前账号没有 designer.read 权限，无法使用 Warehouse Designer。" />
      </Page>
    );
  }

  if (!warehouseId) {
    return (
      <Page title="仓库设计器">
        <Alert type="warning" showIcon message="请先选择有权限的仓库。" />
      </Page>
    );
  }

  return (
    <Page title="仓库设计器" breadcrumb={['主数据与设计', '仓库设计器']}
      description="结构树 + 二维画布 + 属性面板：设计结果就是真实库位，可直接参与上架与库存查询。"
      extra={(
        <Space>
          <Segmented<Mode> value={mode} onChange={(value) => setMode(value)}
            options={[{ label: '设计模式', value: 'design' },
                      { label: '运营模式', value: 'operations' }]} />
          <Button onClick={() => void load()} loading={loading}>刷新</Button>
        </Space>
      )}>
      {error && <Alert type="error" showIcon message={error} style={{ marginBottom: 12 }} />}
      {refreshedAt && (
        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
          数据刷新时间：{refreshedAt}（本阶段不引入推送，手动或定时刷新）
        </Typography.Text>
      )}

      <Row gutter={12} style={{ marginTop: 8 }}>
        <Col span={5}>
          <Card size="small" title="仓库结构" styles={{ body: { padding: 8 } }}>
            <Input.Search allowClear placeholder="搜索库位编码" size="small"
              onChange={(event) => setSearch(event.target.value)} />
            <div style={{ maxHeight: 460, overflow: 'auto', marginTop: 8 }}
              id="designer-tree">
              {(structure?.zones ?? []).map((zone) => (
                <div key={`z-${zone.id}`}>
                  <Typography.Text strong>库区 {zone.code}</Typography.Text>
                  {structure?.aisles.filter((aisle) => aisle.zone_id === zone.id)
                    .map((aisle) => (
                    <div key={`a-${aisle.id}`} style={{ marginInlineStart: 12 }}>
                      <Typography.Text type="secondary">巷道 {aisle.code}</Typography.Text>
                      {structure?.racks.filter((rack) => rack.aisle_id === aisle.id)
                        .map((rack) => (
                          <div key={`r-${rack.id}`} style={{ marginInlineStart: 12 }}>
                            <Typography.Text type="secondary">
                              货架 {rack.code}（{rack.levels ?? '?'} 层）
                            </Typography.Text>
                          </div>
                        ))}
                    </div>
                  ))}
                </div>
              ))}
              <div style={{ marginTop: 8 }}>
                <Typography.Text type="secondary">
                  共 {structure?.counts.locations ?? 0} 个库位 · {structure?.counts.racks ?? 0} 货架
                </Typography.Text>
              </div>
            </div>
            {mode === 'design' && (
              <Space direction="vertical" size={4} style={{ marginTop: 8 }}>
                <Typography.Text style={{ fontSize: 12 }}>当前层位</Typography.Text>
                <Select size="small" style={{ width: '100%' }} allowClear
                  placeholder="地面/全部"
                  value={level ?? undefined}
                  onChange={(value) => setLevel(value ?? null)}
                  options={(structure?.levels ?? []).map((value) => ({
                    value, label: `${value} 层` }))} />
              </Space>
            )}
          </Card>
        </Col>

        <Col span={13}>
          <Card size="small" title={mode === 'design' ? '二维布局（米制）' : '实际占用（真实库存）'}
            extra={(
              <Space size={4}>
                <Button size="small" onClick={() => setScale((value) => Math.min(4, value * 1.2))}>
                  放大
                </Button>
                <Button size="small" onClick={() => setScale((value) => Math.max(0.3, value / 1.2))}>
                  缩小
                </Button>
                <Tag>{Math.round(scale * 100)}%</Tag>
              </Space>
            )}>
            <Stage width={DEFAULT_CANVAS.width} height={DEFAULT_CANVAS.height}
              ref={stageRef as never}
              draggable
              x={offset.x} y={offset.y} scaleX={scale} scaleY={scale}
              onDragEnd={(event) => {
                const position = event.target.position();
                setOffset({ x: position.x, y: position.y });
              }}>
              <Layer>
                {/* Grid: one metre per cell, drawn once for the whole stage. */}
                {Array.from({ length: 60 }).map((_, index) => (
                  <Line key={`gv-${index}`} points={[index * PX_PER_M, 0, index * PX_PER_M, 1600]}
                    stroke="#f0f0f0" strokeWidth={1} listening={false} />
                ))}
                {Array.from({ length: 40 }).map((_, index) => (
                  <Line key={`gh-${index}`} points={[0, index * PX_PER_M, 1600, index * PX_PER_M]}
                    stroke="#f0f0f0" strokeWidth={1} listening={false} />
                ))}
                {zoneBoundary && (
                  <Line
                    points={zoneBoundary.flatMap((point) => [
                      Number(point[0]) * PX_PER_M, Number(point[1]) * PX_PER_M])}
                    closed stroke="#722ed1" dash={[4, 4]} strokeWidth={1} />
                )}
                {dxf && !hiddenLayers.includes('__all__') && dxf.entities
                  .filter((entity) => !hiddenLayers.includes(entity.layer))
                  .slice(0, 2000)
                  .map((entity, index) => entity.type === 'line' && entity.points ? (
                    <Line key={`dxf-${index}`}
                      points={entity.points.flatMap((point) => [point[0] * PX_PER_M,
                                                                 point[1] * PX_PER_M])}
                      stroke="#8c8c8c" strokeWidth={0.5} listening={false} />
                  ) : entity.type === 'polyline' && entity.points ? (
                    <Line key={`dxf-${index}`}
                      points={entity.points.flatMap((point) => [point[0] * PX_PER_M,
                                                                 point[1] * PX_PER_M])}
                      closed={entity.closed} stroke="#bfbfbf" strokeWidth={0.5}
                      listening={false} />
                  ) : null)}
                {locations.slice(0, 2400).map((row) => {
                  const x = Number(row.x_m ?? 0) * PX_PER_M;
                  const y = Number(row.y_m ?? 0) * PX_PER_M;
                  const w = Math.max(6, Number(row.length_cm ?? 120) / 100 * PX_PER_M);
                  const h = Math.max(6, Number(row.width_cm ?? 100) / 100 * PX_PER_M);
                  const fact = occupancyByCode.get(row.code);
                  const fill = mode === 'operations'
                    ? (fact?.capacity_usage_pct === null || fact === undefined
                      ? (fact?.occupied ? '#91caff' : '#f0f0f0')
                      : Number(fact.capacity_usage_pct) > 80 ? '#ffa39e' : '#b7eb8f')
                    : (row.active ? '#d9f7be' : '#f5f5f5');
                  return (
                    <Group key={row.id} x={x} y={y}
                      onClick={() => setSelected(row)}>
                      <Rect width={w} height={h} fill={fill}
                        stroke={selected?.id === row.id ? '#1677ff' : '#8c8c8c'}
                        strokeWidth={selected?.id === row.id ? 2 : 0.5} />
                      {w > 40 && (
                        <KonvaText text={row.code} fontSize={6} fill="#595959"
                          width={w} align="center" />
                      )}
                    </Group>
                  );
                })}
              </Layer>
            </Stage>
            <Space style={{ marginTop: 6 }} wrap>
              <Tag>库位 {locations.length}</Tag>
              {mode === 'operations' && occupancy && (
                <>
                  <Tag color="green">占用 {occupancy.occupied}</Tag>
                  <Tag>空闲 {occupancy.free}</Tag>
                </>
              )}
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                拖动平移 · 放大/缩小 · 点击库位查看属性
              </Typography.Text>
            </Space>
          </Card>
        </Col>

        <Col span={6}>
          <Card size="small" title="属性 / 配置">
            {selected ? (
              <Space direction="vertical" size={4} style={{ width: '100%' }}>
                <Typography.Text strong>{selected.code}</Typography.Text>
                <div><Tag>{selected.kind}</Tag><Tag>{selected.storage_mode}</Tag>
                  <StatusTag state={selected.active ? 'active' : 'disabled'} /></div>
                <Typography.Text style={{ fontSize: 12 }}>
                  坐标：{selected.x_m ?? '未知'}, {selected.y_m ?? '未知'} m<br />
                  尺寸：{selected.length_cm ?? '未知'} × {selected.width_cm ?? '未知'} ×{' '}
                  {selected.height_cm ?? '未知'} cm<br />
                  容量：{selected.capacity
                    ? `${selected.capacity} ${selected.capacity_uom ?? ''}`
                    : '未声明（未知）'}<br />
                  承重：{selected.max_weight ?? '未知'}<br />
                  层位：{selected.level_no ?? '地面'} ·
                  堆叠：{selected.stack ? `${selected.stack.max_layers} 层` : '无'}
                </Typography.Text>
                {mode === 'operations' && occupancyByCode.get(selected.code) && (
                  <>
                    <Typography.Text style={{ fontSize: 12 }}>实际库存：</Typography.Text>
                    {occupancyByCode.get(selected.code)!.on_hand_by_uom.length === 0
                      ? <Typography.Text type="secondary">空（无库存）</Typography.Text>
                      : occupancyByCode.get(selected.code)!.on_hand_by_uom.map((row) => (
                        <Typography.Text key={row.uom} style={{ fontSize: 12 }}>
                          <Quantity value={row.qty} uom={row.uom} />
                        </Typography.Text>
                      ))}
                    <Typography.Text style={{ fontSize: 12 }}>
                      容量使用：{occupancyByCode.get(selected.code)!.capacity_known
                        ? `${occupancyByCode.get(selected.code)!.capacity_usage_pct ?? '—'}%`
                        : '未知（未声明容量）'}
                    </Typography.Text>
                  </>
                )}
                <Space>
                  <Button size="small" onClick={() => void loadLabelBatch([selected.code])
                    .then(() => setPanel('labels'))}>
                    生成标签
                  </Button>
                </Space>
              </Space>
            ) : (
              <EmptyState text="在画布或结构中选择一个库位" />
            )}
          </Card>
        </Col>
      </Row>

      <Tabs
        style={{ marginTop: 12 }}
        activeKey={panel}
        onChange={(key) => {
          setPanel(key as Panel);
          setPlan(null);
        }}
        items={[
          { key: 'rack', label: '货架批量建模', children: (
            <Card size="small">
              {/* `name` namespaces the field ids: two forms on one page must not share ids. */}
              <Form form={rackForm} name="rack" layout="inline" initialValues={{
                aisles: 10, racks_per_aisle: 20, levels_per_rack: 4, slots_per_level: 3,
                aisle_width_m: '3', rack_spacing_m: '0.2', rack_length_m: '2.4',
                rack_depth_m: '1.2', level_height_m: '1.8', start_x_m: '0', start_y_m: '0',
                capacity: '100', capacity_uom: 'EA', storage_mode: 'mixed',
                zone_code: 'A' }}>
                {[
                  ['aisles', '巷道数'], ['racks_per_aisle', '每巷道货架'],
                  ['levels_per_rack', '货架层数'], ['slots_per_level', '每层库位'],
                  ['aisle_width_m', '巷道宽(m)'], ['rack_spacing_m', '货架间距(m)'],
                  ['rack_length_m', '货架长(m)'], ['rack_depth_m', '货架深(m)'],
                  ['level_height_m', '层高(m)'], ['start_x_m', '起始 X(m)'],
                  ['start_y_m', '起始 Y(m)'], ['capacity', '容量'],
                  ['capacity_uom', '容量单位'], ['zone_code', '库区编码'],
                ].map(([name, label]) => (
                  <Form.Item key={name} name={name} label={label}>
                    <Input style={{ width: 110 }} />
                  </Form.Item>
                ))}
                <Form.Item name="storage_mode" label="存储模式">
                  <Select style={{ width: 110 }} options={[
                    { value: 'mixed', label: '混放' }, { value: 'random', label: '随机' },
                    { value: 'fixed', label: '固定' }]} />
                </Form.Item>
                <Space>
                  <Button type="primary" loading={busy}
                    onClick={() => void runPreview({
                      kind: 'rack_grid', ...rackForm.getFieldsValue(),
                    })}>
                    服务端预览
                  </Button>
                  <Button disabled={!plan?.applicable} loading={busy}
                    onClick={() => void runApply({ kind: 'rack_grid',
                                                  ...rackForm.getFieldsValue() },
                                                 '库位已生成')}>
                    应用
                  </Button>
                  <Button onClick={() => void saveDraft(token, warehouseId, 'rack_grid',
                    rackForm.getFieldValue('zone_code') ?? 'rack',
                    rackForm.getFieldsValue()).then(() => message.success('草稿已保存'))}>
                    保存草稿
                  </Button>
                </Space>
              </Form>
              <PlanResult plan={plan} />
            </Card>
          ) },
          { key: 'floor', label: '地堆区域', children: (
            <Card size="small">
              <Form form={floorForm} name="floor" layout="inline" initialValues={{
                area_x_m: '0', area_y_m: '0', width_m: '6', depth_m: '4',
                pallet_length_m: '1.2', pallet_width_m: '1.0',
                gap_m: '0.1', max_layers: 1, zone_code: 'FLOOR',
              }}>
                {[['area_x_m', '区域 X(m)'], ['area_y_m', '区域 Y(m)'],
                  ['width_m', '区域宽(m)'], ['depth_m', '区域深(m)'],
                  ['pallet_length_m', '托盘长(m)'], ['pallet_width_m', '托盘宽(m)'],
                  ['gap_m', '间距(m)'], ['max_layers', '最大堆叠层'],
                  ['stack_max_weight', '堆叠总承重'], ['zone_code', '库区编码'],
                ].map(([name, label]) => (
                  <Form.Item key={name} name={name} label={label}>
                    <Input style={{ width: 110 }} />
                  </Form.Item>
                ))}
                <Space>
                  <Button type="primary" loading={busy} onClick={() => {
                    const values = floorForm.getFieldsValue();
                    const x0 = Number(values.area_x_m ?? 0);
                    const y0 = Number(values.area_y_m ?? 0);
                    const width = Number(values.width_m ?? 6);
                    const depth = Number(values.depth_m ?? 4);
                    void runPreview({
                      kind: 'floor_area',
                      boundary: bbox(x0, y0, width, depth),
                      pallet_length_m: values.pallet_length_m,
                      pallet_width_m: values.pallet_width_m,
                      gap_m: values.gap_m,
                      max_layers: Number(values.max_layers ?? 1),
                      stack_max_weight: values.stack_max_weight,
                      zone_code: values.zone_code,
                    });
                  }}>
                    服务端预览
                  </Button>
                  <Button disabled={!plan?.applicable} loading={busy} onClick={() => {
                    const values = floorForm.getFieldsValue();
                    const x0 = Number(values.area_x_m ?? 0);
                    const y0 = Number(values.area_y_m ?? 0);
                    const width = Number(values.width_m ?? 6);
                    const depth = Number(values.depth_m ?? 4);
                    void runApply({
                      kind: 'floor_area',
                      boundary: bbox(x0, y0, width, depth),
                      pallet_length_m: values.pallet_length_m,
                      pallet_width_m: values.pallet_width_m,
                      gap_m: values.gap_m,
                      max_layers: Number(values.max_layers ?? 1),
                      stack_max_weight: values.stack_max_weight,
                      zone_code: values.zone_code,
                    }, '地堆区域已生成');
                  }}>
                    应用
                  </Button>
                </Space>
              </Form>
              <PlanResult plan={plan} />
            </Card>
          ) },
          { key: 'excel', label: 'Excel 导入导出', children: (
            <Card size="small">
              <Space wrap style={{ marginBottom: 12 }}>
                <Button onClick={() => void runExcel('template')}>下载模板</Button>
                <Button onClick={() => void runExcel('export')}>导出当前配置</Button>
                <label style={{ display: 'inline-block' }}>
                  <input type="file" accept=".xlsx" style={{ display: 'none' }}
                    id="designer-excel"
                    onChange={(event) => {
                      const file = event.target.files?.[0];
                      if (file) void uploadExcel(file);
                    }} />
                  <Button onClick={() => document.getElementById('designer-excel')?.click()}>
                    选择文件预览
                  </Button>
                </label>
                <Button type="primary" disabled={!excelPreview?.applicable} loading={busy}
                  onClick={() => void runApply({ kind: 'excel', rows: excelRows },
                    '导入已应用')}>
                  应用到系统
                </Button>
              </Space>
              {excelPreview && (
                <>
                  <Space>
                    <Tag color="green">新增 {excelPreview.counts.creates ?? 0}</Tag>
                    <Tag color="blue">更新 {excelPreview.counts.updates ?? 0}</Tag>
                    <Tag color={excelPreview.conflicts.length ? 'red' : 'default'}>
                      阻断错误 {excelPreview.conflicts.length}
                    </Tag>
                  </Space>
                  <Table size="small" style={{ marginTop: 8 }} rowKey="row"
                    pagination={{ pageSize: 6 }} dataSource={excelPreview.conflicts}
                    locale={{ emptyText: <EmptyState text="没有阻断性错误" /> }}
                    columns={[
                      { title: '行', dataIndex: 'row', width: 60 },
                      { title: '编码', dataIndex: 'code', width: 160 },
                      { title: '错误', dataIndex: 'kind', width: 160 },
                      { title: '说明', dataIndex: 'message' },
                    ]} />
                </>
              )}
            </Card>
          ) },
          { key: 'dxf', label: 'CAD 底图', children: (
            <Card size="small">
              <Space wrap>
                <input type="file" accept=".dxf" style={{ display: 'none' }}
                  id="designer-dxf"
                  onChange={(event) => {
                    const file = event.target.files?.[0];
                    if (file) void uploadDxf(file);
                  }} />
                <Button onClick={() => document.getElementById('designer-dxf')?.click()}>
                  上传 DXF
                </Button>
                <Select style={{ width: 120 }} value={dxfScale} onChange={setDxfScale}
                  options={[{ value: '1', label: '1:1' }, { value: '2', label: '比例 ×2' },
                            { value: '0.5', label: '比例 ×0.5' }]} />
                {dxf && (
                  <>
                    <Tag>单位 {dxf.unit}</Tag>
                    <Tag>包围盒 {dxf.bounds.max_x} × {dxf.bounds.max_y} m</Tag>
                    <Tag color={dxf.truncated ? 'orange' : 'default'}>
                      {dxf.entities.length} 个图元
                    </Tag>
                  </>
                )}
              </Space>
              {dxf && (
                <div style={{ marginTop: 8 }}>
                  <Typography.Text style={{ fontSize: 12 }}>图层：</Typography.Text>
                  {dxf.layers.map((layer) => (
                    <Tag key={layer.name} color={hiddenLayers.includes(layer.name)
                      ? 'default' : 'blue'}
                      style={{ cursor: 'pointer' }}
                      onClick={() => setHiddenLayers((current) => current.includes(layer.name)
                        ? current.filter((item) => item !== layer.name)
                        : [...current, layer.name])}>
                      {layer.name}（{layer.entities}）
                    </Tag>
                  ))}
                  <Typography.Paragraph type="secondary" style={{ fontSize: 12, marginTop: 8 }}>
                    底图仅用于标定与描绘：确认区域后套用「货架批量建模」参数生成真实库位，
                    DXF 本身不会自动生成资源。
                  </Typography.Paragraph>
                </div>
              )}
            </Card>
          ) },
          { key: 'labels', label: '库位标签', children: (
            <Card size="small">
              <Space style={{ marginBottom: 8 }}>
                <Button onClick={() => void loadLabelBatch(locations.slice(0, 20)
                  .map((row) => row.code))}>
                  批量生成（前 20 个可见库位）
                </Button>
                <Button onClick={() => window.print()}>打印</Button>
              </Space>
              {labels.length === 0 ? (
                <EmptyState text="选择库位后生成 Code 128 标签" />
              ) : (
                <Space wrap>
                  {labels.map((label) => (
                    <div key={label.code} style={{ border: '1px solid #eee',
                                                   padding: 6, textAlign: 'center' }}>
                      <div dangerouslySetInnerHTML={{ __html: label.svg }} />
                      <Typography.Text style={{ fontSize: 12 }}>{label.code}</Typography.Text>
                    </div>
                  ))}
                </Space>
              )}
            </Card>
          ) },
        ]}
      />
    </Page>
  );
}

function PlanResult({ plan }: { plan: DesignerPlan | null }) {
  if (!plan) return null;
  return (
    <div style={{ marginTop: 12 }}>
      <Space wrap>
        {Object.entries(plan.counts).map(([key, value]) => (
          <Statistic key={key} title={key} value={value}
            valueStyle={{ fontSize: 16 }} style={{ minWidth: 90 }} />
        ))}
        <Tag color={plan.applicable ? 'green' : 'red'}>
          {plan.applicable ? '可应用' : `${plan.conflicts.length} 个冲突`}
        </Tag>
      </Space>
      {plan.conflicts.length > 0 && (
        <Table size="small" style={{ marginTop: 8 }} rowKey={(row) => `${row.kind}-${row.code ?? row.message}`}
          pagination={{ pageSize: 5 }} dataSource={plan.conflicts}
          columns={[
            { title: '类型', dataIndex: 'kind', width: 160 },
            { title: '编码', dataIndex: 'code', width: 200 },
            { title: '说明', dataIndex: 'message' },
          ]} />
      )}
    </div>
  );
}
