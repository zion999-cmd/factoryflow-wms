import { Alert, Button, Card, Col, Form, Input, Row, Segmented, Select, Space, Statistic,
  Table, Tag, Tabs, Tooltip, Typography, message } from 'antd';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Circle, Group, Layer, Line, Rect, Stage, Text as KonvaText } from 'react-konva';
import { useSession } from '../../app/session-context';
import {
  DesignerLocation, DesignerPlan, DesignerStructure, DxfParsed, ImportPreview, LabelRow,
  Occupancy, excelBytes, getDraft, listBackgrounds, listDrafts, loadLabels, loadOccupancy,
  loadStructure, parseDxf, previewDesign, previewWorkbook,
} from '../../api/designer';
import { useSubmission, type SubmissionOutcome } from '../../api/submission';
import { describeError } from '../../api/errors';
import { Page } from '../../components/Page';
import { EmptyState } from '../../components/EmptyState';
import { StatusTag } from '../../components/StatusTag';
import { Quantity } from '../../components/Quantity';

type Mode = 'design' | 'operations';
type Panel = 'rack' | 'floor' | 'multiple' | 'excel' | 'dxf' | 'drafts' | 'labels';

const PX_PER_M = 24;
const PAGE_SIZE = 500;
const CANVAS = { width: 880, height: 520 };

interface Point { x: number; y: number }
interface Region { points: Point[]; closed: boolean }

/** Metres → pixels. One place so the ruler, the shapes and hit-testing agree. */
function px(value: number) {
  return value * PX_PER_M;
}

export function DesignerPage() {
  const { token, can, warehouses, scope } = useSession();
  const submit = useSubmission();
  const warehouseId = scope.warehouseId ?? warehouses[0]?.id ?? null;

  const [mode, setMode] = useState<Mode>('design');
  const [panel, setPanel] = useState<Panel>('rack');
  const [structure, setStructure] = useState<DesignerStructure | null>(null);
  const [occupancy, setOccupancy] = useState<Occupancy | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [level, setLevel] = useState<number | null>(null);
  const [search, setSearch] = useState('');
  const [filter, setFilter] = useState<{ zoneId?: number; rackId?: number }>({});
  const [page, setPage] = useState(0);
  const [selected, setSelected] = useState<DesignerLocation | null>(null);
  const [multi, setMulti] = useState<DesignerLocation[]>([]);
  const [zoom, setZoom] = useState(1);
  // The canvas fits the loaded block instead of assuming a 0,0 origin: a 2400-location grid or a
  // block placed at 300 m must still be visible after a search.
  const [view, setView] = useState({ scale: 1, x: 20, y: 20 });
  const [refreshedAt, setRefreshedAt] = useState<string | null>(null);

  const [drawMode, setDrawMode] = useState<'none' | 'rect' | 'polygon'>('none');
  const [draftRegion, setDraftRegion] = useState<Region | null>(null);
  const [polygon, setPolygon] = useState<Point[]>([]);
  const [snap, setSnap] = useState(true);
  const [dragCode, setDragCode] = useState<string | null>(null);
  const [dragDelta, setDragDelta] = useState<Point>({ x: 0, y: 0 });

  const [plan, setPlan] = useState<DesignerPlan | null>(null);
  const [busy, setBusy] = useState(false);
  const [rackForm] = Form.useForm();
  const [floorForm] = Form.useForm();
  const [bulkForm] = Form.useForm();
  const [dxf, setDxf] = useState<DxfParsed | null>(null);
  const [hiddenLayers, setHiddenLayers] = useState<string[]>([]);
  const [dxfScale, setDxfScale] = useState('1');
  const [dxfRotation, setDxfRotation] = useState('0');
  const [dxfOrigin, setDxfOrigin] = useState({ x: '0', y: '0' });
  const [excelPreview, setExcelPreview] = useState<ImportPreview | null>(null);
  const [excelBase64, setExcelBase64] = useState<string | null>(null);
  const [drafts, setDrafts] = useState<{ id: number; kind: string; name: string;
                                        status: string; created_at?: string }[]>([]);
  // Preview history: index 0 is "nothing previewed", each later entry a previewed plan.
  const [previewHistory, setPreviewHistory] = useState<(DesignerPlan | null)[]>([null]);
  const [previewIndex, setPreviewIndex] = useState(0);
  const [labels, setLabels] = useState<LabelRow[]>([]);
  const [copySource, setCopySource] = useState<{ id: number; code: string } | null>(null);
  const [copyTarget, setCopyTarget] = useState('');
  const [copyX, setCopyX] = useState('0');
  const [copyY, setCopyY] = useState('0');
  const loadSeq = useRef(0);

  const load = useCallback(async () => {
    if (!token || !warehouseId) return;
    const seq = ++loadSeq.current;
    setLoading(true);
    setError(null);
    try {
      const nextStructure = await loadStructure(token, warehouseId, {
        zoneId: filter.zoneId, rackId: filter.rackId,
        levelNo: level ?? undefined, search: search.trim() || undefined,
        offset: page * PAGE_SIZE, limit: PAGE_SIZE,
      });
      if (seq !== loadSeq.current) return;
      setStructure(nextStructure);
      if (mode === 'operations') {
        const data = await loadOccupancy(token, warehouseId, {
          zoneId: filter.zoneId, ownerId: scope.ownerId ?? undefined, limit: 2000 });
        if (seq !== loadSeq.current) return;
        setOccupancy(data);
      } else {
        setOccupancy(null);
      }
      setRefreshedAt(new Date().toLocaleTimeString());
    } catch (cause) {
      if (seq === loadSeq.current) setError(describeError(cause));
    } finally {
      if (seq === loadSeq.current) setLoading(false);
    }
  }, [token, warehouseId, mode, level, filter.zoneId, filter.rackId, search, page,
      scope.ownerId]);

  useEffect(() => {
    void load();
  }, [load]);

  // Scope switch or a settled submission invalidates what is on screen.
  useEffect(() => {
    const handler = () => void load();
    window.addEventListener('ffwms:reload', handler);
    return () => window.removeEventListener('ffwms:reload', handler);
  }, [load]);

  useEffect(() => {
    setSelected(null);
    setMulti([]);
    setPlan(null);
    setPreviewHistory([null]);
    setPreviewIndex(0);
    setPage(0);
  }, [warehouseId, scope.ownerId]);

  // Switching warehouse invalidates anything selected from the previous one: a stale code would
  // be applied to the wrong warehouse (or refused as "unknown location").
  const loadedWarehouse = structure?.warehouse.id ?? null;
  useEffect(() => {
    setSelected(null);
    setMulti([]);
    setPlan(null);
    setDragCode(null);
    setLabels([]);
    setExcelPreview(null);
  }, [loadedWarehouse]);

  // A filter belongs to the warehouse it was chosen in. Drop it only when it is not valid for
  // the warehouse now on screen (a zone id from another warehouse filters everything away).
  useEffect(() => {
    const zones = structure?.zones ?? [];
    if (filter.zoneId !== undefined && !zones.some((zone) => zone.id === filter.zoneId)) {
      setFilter({});
      setPage(0);
    }
    if (filter.rackId !== undefined
        && !(structure?.racks ?? []).some((rack) => rack.id === filter.rackId)) {
      setFilter((current) => ({ zoneId: current.zoneId }));
      setPage(0);
    }
  }, [structure, filter.zoneId, filter.rackId]);

  useEffect(() => {
    if (!token || !warehouseId || panel !== 'drafts') return;
    void listDrafts(token, warehouseId).then((result) => setDrafts(result.drafts))
      .catch((cause) => setError(describeError(cause)));
  }, [token, warehouseId, panel]);

  const locations = structure?.locations ?? [];

  useEffect(() => {
    const withGeometry = (structure?.locations ?? [])
      .filter((row) => row.x_m !== null && row.y_m !== null);
    if (withGeometry.length === 0) {
      setView({ scale: 1, x: 20, y: 20 });
      return;
    }
    const xs = withGeometry.map((row) => Number(row.x_m));
    const ys = withGeometry.map((row) => Number(row.y_m));
    const widths = withGeometry.map((row) => Number(row.length_cm ?? 120) / 100);
    const heights = withGeometry.map((row) => Number(row.width_cm ?? 100) / 100);
    const minX = Math.min(...xs);
    const minY = Math.min(...ys);
    const maxX = Math.max(...xs.map((value, index) => value + (widths[index] ?? 0)));
    const maxY = Math.max(...ys.map((value, index) => value + (heights[index] ?? 0)));
    const spanX = Math.max(1, (maxX - minX) * PX_PER_M);
    const spanY = Math.max(1, (maxY - minY) * PX_PER_M);
    const scale = Math.min((CANVAS.width - 40) / spanX, (CANVAS.height - 40) / spanY);
    setView({ scale: Math.min(scale, 1.5), x: 20 - minX * PX_PER_M * scale,
              y: 20 - minY * PX_PER_M * scale });
  }, [structure]);
  const occupancyByCode = useMemo(() => {
    const map = new Map<string, Occupancy['rows'][number]>();
    for (const row of occupancy?.rows ?? []) map.set(row.code, row);
    return map;
  }, [occupancy]);

  const visibleZones = structure?.zones ?? [];
  const aislesOfZone = useMemo(() => {
    const map = new Map<number, NonNullable<DesignerStructure['aisles']>>();
    for (const aisle of structure?.aisles ?? []) {
      if (aisle.zone_id === null || aisle.zone_id === undefined) continue;
      const list = map.get(aisle.zone_id) ?? [];
      list.push(aisle);
      map.set(aisle.zone_id, list);
    }
    return map;
  }, [structure]);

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
      const next = await previewDesign(token, { warehouse_id: warehouseId, ...payload });
      setPlan(next);
      setPreviewHistory((history) => {
        const kept = history.slice(0, previewIndex + 1);
        return [...kept, next].slice(-21);
      });
      setPreviewIndex((index) => Math.min(index + 1, 20));
    } catch (cause) {
      setError(describeError(cause));
    } finally {
      setBusy(false);
    }
  }

  async function runApply(payload: Record<string, unknown>, okText: string,
                          digest?: string) {
    if (!token || !warehouseId) return;
    setBusy(true);
    setError(null);
    const outcome = await submit.write('CAP-DSN-003', {
      warehouse_id: warehouseId, ...payload,
      ...(digest ? { plan_digest: digest } : {}),
    });
    setBusy(false);
    if (!report(outcome, okText)) return;
    setPlan(null);
    await load();
  }

  async function runDraftWrite(payload: Record<string, unknown>, okText: string) {
    const outcome = await submit.write('CAP-DSN-009', { warehouse_id: warehouseId, ...payload });
    if (report(outcome, okText)) await load();
  }

  async function downloadExcel(action: 'template' | 'export') {
    if (!token || !warehouseId) return;
    try {
      const { filename, base64 } = await excelBytes(token, warehouseId, action);
      saveBlob(base64, filename);
    } catch (cause) {
      setError(describeError(cause));
    }
  }

  async function uploadExcel(file: File) {
    if (!token || !warehouseId) return;
    try {
      const base64 = await fileToBase64(file);
      // A new file invalidates the previous preview: the apply button must not still be armed
      // for a batch that is no longer on screen.
      setExcelPreview(null);
      // The *whole* workbook goes to the server: the browser does not keep a truncated sample.
      setExcelBase64(base64);
      setExcelPreview(await previewWorkbook(token, warehouseId, base64));
    } catch (cause) {
      setError(describeError(cause));
    }
  }

  async function uploadDxf(file: File) {
    if (!token || !warehouseId) return;
    try {
      const base64 = await fileToBase64(file);
      setDxf(await parseDxf(token, warehouseId, base64, {
        name: file.name, scale: dxfScale === '1' ? undefined : dxfScale }));
    } catch (cause) {
      setError(describeError(cause));
    }
  }

  async function generateLabels(selection: { codes?: string[]; zoneId?: number;
                                            rackId?: number }) {
    if (!token || !warehouseId) return;
    try {
      setLabels((await loadLabels(token, warehouseId, selection, 1)).labels);
    } catch (cause) {
      setError(describeError(cause));
    }
  }

  /** The bulk form's non-empty fields become the change set (server validates the rest). */
  function bulkChanges(): Record<string, unknown> {
    const values = bulkForm.getFieldsValue() as Record<string, unknown>;
    const changes: Record<string, unknown> = {};
    for (const [key, value] of Object.entries(values)) {
      if (value !== '' && value !== undefined && value !== null) changes[key] = value;
    }
    return changes;
  }

  function previewBulk() {
    return runPreview({ kind: 'bulk_edit', codes: multi.map((row) => row.code),
                        changes: bulkChanges() });
  }

  function applyBulk() {
    return runApply({ kind: 'bulk_edit', codes: multi.map((row) => row.code),
                      changes: bulkChanges() }, '批量编辑已应用', plan?.plan_digest);
  }

  function previewCopy() {
    return runPreview({ kind: 'duplicate_area', zone_id: copySource?.id,
                        target_zone_code: copyTarget,
                        offset_x_m: copyX || '0', offset_y_m: copyY || '0' });
  }

  function applyCopy() {
    return runApply({ kind: 'duplicate_area', zone_id: copySource?.id,
                      target_zone_code: copyTarget,
                      offset_x_m: copyX || '0', offset_y_m: copyY || '0' },
                    '区域配置已复制', plan?.plan_digest);
  }

  function selectLocation(row: DesignerLocation, additive: boolean) {
    setSelected(row);
    setMulti((current) => {
      if (!additive) return [row];
      return current.some((item) => item.id === row.id)
        ? current.filter((item) => item.id !== row.id)
        : [...current, row];
    });
  }

  const regionPoints = draftRegion?.points ?? [];

  return (
    <Page title="仓库设计器" breadcrumb={['主数据与设计', '仓库设计器']}
      description="结构树 + 二维画布 + 属性面板：设计结果就是真实库位，可直接参与上架与库存查询。"
      extra={(
        <Space>
          <Segmented<Mode> value={mode}
            onChange={(value) => { setMode(value); setPlan(null); }}
            options={[{ label: '设计模式', value: 'design' },
                      { label: '运营模式', value: 'operations' }]} />
          <Button onClick={() => void load()} loading={loading}>刷新</Button>
        </Space>
      )}>
      {error && <Alert type="error" showIcon message={error} style={{ marginBottom: 12 }} />}
      <Space wrap size={12} style={{ marginBottom: 8 }}>
        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
          全仓 {structure?.warehouse_locations ?? 0} 库位 · 当前筛选 {structure?.filtered ?? 0} ·
          已加载 {structure?.loaded ?? 0}
          {structure?.has_more ? '（还有更多）' : ''}
        </Typography.Text>
        {refreshedAt && (
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            刷新时间 {refreshedAt}（手动或定时；本阶段无推送）
          </Typography.Text>
        )}
      </Space>

      <Row gutter={12}>
        <Col span={5}>
          <Card size="small" title="仓库结构" styles={{ body: { padding: 8 } }}>
            <Input.Search allowClear placeholder="搜索库位（全仓，服务端）" size="small"
              onSearch={(value) => { setSearch(value); setPage(0); }} />
            {mode === 'design' && (
              <Space direction="vertical" size={4} style={{ marginTop: 6, width: '100%' }}>
                <Select size="small" style={{ width: '100%' }} allowClear placeholder="全部库区"
                  value={filter.zoneId}
                  onChange={(value) => { setFilter((f) => ({ ...f, zoneId: value,
                                                             rackId: undefined }));
                                          setPage(0); }}
                  options={visibleZones.map((zone) => ({ value: zone.id,
                                                         label: `库区 ${zone.code}` }))} />
                <Select size="small" style={{ width: '100%' }} allowClear placeholder="全部层位"
                  value={level ?? undefined}
                  onChange={(value) => { setLevel(value ?? null); setPage(0); }}
                  options={(structure?.levels ?? []).map((value) => ({ value,
                                                                       label: `${value} 层` }))} />
              </Space>
            )}
            <div id="designer-tree" style={{ maxHeight: 380, overflow: 'auto', marginTop: 8 }}>
              {visibleZones.map((zone) => (
                <div key={`z-${zone.id}`}>
                  <Typography.Text strong
                    onClick={() => {
                      setFilter({ zoneId: zone.id });
                      setCopySource({ id: zone.id, code: zone.code });
                      setPage(0);
                    }}
                    style={{ cursor: 'pointer' }}>
                    库区 {zone.code}
                  </Typography.Text>
                  {(aislesOfZone.get(zone.id) ?? []).map((aisle) => (
                    <div key={`a-${aisle.id}`} style={{ marginInlineStart: 12 }}>
                      <Typography.Text type="secondary">巷道 {aisle.code}</Typography.Text>
                      {(structure?.racks ?? []).filter((rack) => rack.aisle_id === aisle.id)
                        .map((rack) => (
                          <div key={`r-${rack.id}`} style={{ marginInlineStart: 12 }}>
                            <Typography.Text type="secondary"
                              onClick={() => { setFilter({ zoneId: zone.id, rackId: rack.id });
                                               setPage(0); }}
                              style={{ cursor: 'pointer' }}>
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
                  {structure?.counts.racks ?? 0} 货架 · {structure?.counts.zones ?? 0} 库区
                </Typography.Text>
              </div>
              {/* Matched locations: the search runs on the server, so the list reaches the
                  last location of a large warehouse. Clicking one selects it on the canvas. */}
              {locations.length > 0 && (
                <div id="designer-results" style={{ marginTop: 8 }}>
                  <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                    匹配库位（前 20）
                  </Typography.Text>
                  <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4, marginTop: 4 }}>
                    {locations.slice(0, 20).map((row) => (
                      <Tag key={row.id} style={{ cursor: 'pointer' }}
                        color={multi.some((item) => item.id === row.id) ? 'blue' : undefined}
                        onClick={(event) => selectLocation(row, Boolean(event.shiftKey
                          || event.metaKey || event.ctrlKey))}>
                        {row.code}
                      </Tag>
                    ))}
                  </div>
                </div>
              )}
            </div>
            <Space size={4} style={{ marginTop: 8 }}>
              <Button size="small" disabled={page === 0} onClick={() => setPage((p) => p - 1)}>
                上一页
              </Button>
              <Tag>{page + 1}</Tag>
              <Button size="small" disabled={!structure?.has_more}
                onClick={() => setPage((p) => p + 1)}>
                下一页
              </Button>
            </Space>
          </Card>
        </Col>

        <Col span={13}>
          <Card size="small" title={mode === 'design' ? '二维布局（米制）' : '实际占用（真实库存）'}
            extra={(
              <Space size={4} wrap>
                <Button size="small" type={drawMode === 'rect' ? 'primary' : 'default'}
                  onClick={() => { setDrawMode(drawMode === 'rect' ? 'none' : 'rect');
                                   setPolygon([]); }}>
                  画矩形
                </Button>
                <Button size="small" type={drawMode === 'polygon' ? 'primary' : 'default'}
                  onClick={() => { setDrawMode(drawMode === 'polygon' ? 'none' : 'polygon');
                                   setPolygon([]); }}>
                  画多边形
                </Button>
                <Tooltip title="拖动时吸附到 0.1 m">
                  <Button size="small" type={snap ? 'primary' : 'default'}
                    onClick={() => setSnap((value) => !value)}>吸附</Button>
                </Tooltip>
                <Button size="small" onClick={() => setZoom((value) => Math.min(4, value * 1.2))}>
                  放大
                </Button>
                <Button size="small" onClick={() => setZoom((value) => Math.max(0.3, value / 1.2))}>
                  缩小
                </Button>
                <Tag>{Math.round(zoom * 100)}%</Tag>
              </Space>
            )}>
            <Stage width={CANVAS.width} height={CANVAS.height} draggable={drawMode === 'none'}
              scaleX={view.scale * zoom} scaleY={view.scale * zoom}
              x={view.x} y={view.y}
              onWheel={(event) => {
                event.evt.preventDefault();
                const direction = event.evt.deltaY > 0 ? -1 : 1;
                setZoom((value) => Math.max(0.3, Math.min(4, value + direction * 0.1)));
              }}
              onMouseDown={(event) => {
                const stage = event.target.getStage();
                const pointer = stage?.getPointerPosition();
                if (!pointer || drawMode === 'none') return;
                const point = {
                  x: (pointer.x - view.x) / (PX_PER_M * view.scale * zoom),
                  y: (pointer.y - view.y) / (PX_PER_M * view.scale * zoom) };
                const snapped = snap
                  ? { x: Math.round(point.x * 10) / 10, y: Math.round(point.y * 10) / 10 }
                  : point;
                if (drawMode === 'rect') {
                  // Click-drag-release or click-move-click both work: an open rectangle is
                  // closed by the next click instead of being restarted.
                  if (!draftRegion || draftRegion.closed) {
                    setDraftRegion({ points: [snapped, snapped], closed: false });
                  } else {
                    const anchor = draftRegion.points[0] ?? snapped;
                    const degenerate = anchor.x === snapped.x || anchor.y === snapped.y;
                    setDraftRegion(degenerate
                      ? { points: [anchor, snapped], closed: false }
                      : { points: [anchor, snapped], closed: true });
                  }
                } else {
                  setPolygon((current) => [...current, snapped]);
                }
              }}
              onMouseMove={(event) => {
                const stage = event.target.getStage();
                const pointer = stage?.getPointerPosition();
                if (!pointer) return;
                const point = {
                  x: (pointer.x - view.x) / (PX_PER_M * view.scale * zoom),
                  y: (pointer.y - view.y) / (PX_PER_M * view.scale * zoom) };
                const snapped = snap
                  ? { x: Math.round(point.x * 10) / 10, y: Math.round(point.y * 10) / 10 }
                  : point;
                if (drawMode === 'rect' && draftRegion && !draftRegion.closed) {
                  const anchor = draftRegion.points[0] ?? snapped;
                  setDraftRegion({ points: [anchor, snapped], closed: false });
                }
              }}
              onMouseUp={() => {
                // A drag that already produced a real rectangle is closed here; a click that
                // has not moved yet stays open for the second click.
                if (drawMode === 'rect' && draftRegion && !draftRegion.closed) {
                  const [anchor, corner] = draftRegion.points;
                  if (anchor && corner && (anchor.x !== corner.x && anchor.y !== corner.y)) {
                    setDraftRegion({ ...draftRegion, closed: true });
                  }
                }
              }}>
              <Layer>
                {Array.from({ length: 80 }).map((_, index) => (
                  <Line key={`gv-${index}`} points={[index * PX_PER_M, 0, index * PX_PER_M, 2400]}
                    stroke="#f2f2f2" listening={false} />
                ))}
                {Array.from({ length: 60 }).map((_, index) => (
                  <Line key={`gh-${index}`} points={[0, index * PX_PER_M, 2000, index * PX_PER_M]}
                    stroke="#f2f2f2" listening={false} />
                ))}
                {/* Ruler: every 5 m, so a coordinate can be read off the canvas. */}
                {Array.from({ length: 40 }).map((_, index) => (
                  <KonvaText key={`rt-${index}`} x={index * 5 * PX_PER_M} y={2}
                    text={`${index * 5}`} fontSize={8} fill="#bfbfbf" listening={false} />
                ))}

                {dxf && (
                  <Group rotation={Number(dxfRotation)}
                    x={Number(dxfOrigin.x) * PX_PER_M} y={Number(dxfOrigin.y) * PX_PER_M}>
                    {dxf.entities
                      .filter((entity) => !hiddenLayers.includes(entity.layer))
                      .slice(0, 4000)
                      .map((entity, index) => entity.type === 'line' && entity.points ? (
                        <Line key={`dxf-${index}`}
                          points={entity.points.flatMap((point) => [px(point[0]), px(point[1])])}
                          stroke="#bfbfbf" strokeWidth={0.4} listening={false} />
                      ) : entity.type === 'polyline' && entity.points ? (
                        <Line key={`dxf-${index}`}
                          points={entity.points.flatMap((point) => [px(point[0]), px(point[1])])}
                          closed={entity.closed} stroke="#8c8c8c" strokeWidth={0.6}
                          listening={false} />
                      ) : entity.type === 'circle' && entity.center ? (
                        <Circle key={`dxf-${index}`} x={px(entity.center[0])}
                          y={px(entity.center[1])} radius={px(entity.radius_m ?? 0)}
                          stroke="#bfbfbf" strokeWidth={0.4} listening={false} />
                      ) : null)}
                  </Group>
                )}

                {regionPoints.length === 2 && regionPoints[0] && regionPoints[1] && (
                  <Rect
                    x={px(Math.min(regionPoints[0].x, regionPoints[1].x))}
                    y={px(Math.min(regionPoints[0].y, regionPoints[1].y))}
                    width={px(Math.abs(regionPoints[1].x - regionPoints[0].x))}
                    height={px(Math.abs(regionPoints[1].y - regionPoints[0].y))}
                    stroke="#722ed1" dash={[6, 4]} strokeWidth={1.5} listening={false} />
                )}
                {regionPoints.length > 2 && (
                  <Line points={regionPoints.flatMap((point) => [px(point.x), px(point.y)])}
                    closed stroke="#722ed1" fill="rgba(114,46,209,0.08)" strokeWidth={1.5}
                    listening={false} />
                )}
                {polygon.length > 0 && (
                  <Line points={polygon.flatMap((point) => [px(point.x), px(point.y)])}
                    stroke="#fa8c16" strokeWidth={1.5} listening={false} />
                )}
                {polygon.map((point, index) => (
                  <Circle key={`pv-${index}`} x={px(point.x)} y={px(point.y)} radius={3}
                    fill="#fa8c16" />
                ))}

                {locations.map((row) => {
                  if (row.x_m === null || row.y_m === null) return null;
                  const x = px(Number(row.x_m));
                  const y = px(Number(row.y_m));
                  const width = Math.max(6, px(Number(row.length_cm ?? 120) / 100));
                  const height = Math.max(6, px(Number(row.width_cm ?? 100) / 100));
                  const fact = occupancyByCode.get(row.code);
                  const isSelected = selected?.id === row.id
                    || multi.some((item) => item.id === row.id);
                  const physical = fact?.physical_occupancy;
                  const fill = mode === 'operations'
                    ? (physical === 'unknown'
                      // Visible-empty but unprovable: neither green (free) nor blue (ours).
                      ? '#fadb14'
                      : (fact?.capacity_known
                        ? (Number(fact.capacity_usage_pct ?? 0) > 80 ? '#ffa39e' : '#b7eb8f')
                        : (fact?.occupied ? '#91caff' : '#f0f0f0')))
                    : (row.active ? '#d9f7be' : '#f5f5f5');
                  return (
                    <Group key={row.id} x={x} y={y}
                      draggable={mode === 'design'}
                      onClick={(event) => selectLocation(row, Boolean(event.evt.shiftKey
                        || event.evt.metaKey || event.evt.ctrlKey))}
                      onDragEnd={(event) => {
                        const position = event.target.position();
                        setDragCode(row.code);
                        // Konva reports the group's position in stage pixels at the current
                        // scale; convert back to metres for the confirmation prompt.
                        const factor = PX_PER_M * view.scale * zoom;
                        setDragDelta({ x: position.x / factor - Number(row.x_m),
                                       y: position.y / factor - Number(row.y_m) });
                        setPanel('multiple');
                        message.info(`已选择移动 ${row.code}：在「批量与复制」中确认以生成预览`);
                      }}>
                      <Rect width={width} height={height} fill={fill}
                        stroke={isSelected ? '#1677ff' : '#8c8c8c'}
                        strokeWidth={isSelected ? 2 : 0.5} />
                      {width > 46 && (
                        <KonvaText text={row.code} fontSize={6} fill="#595959"
                          width={width} align="center" />
                      )}
                    </Group>
                  );
                })}
              </Layer>
            </Stage>
            <Space wrap style={{ marginTop: 6 }}>
              <Tag>本页 {locations.length}</Tag>
              {mode === 'operations' && occupancy && (
                <>
                  <Tag color="green">本页可见占用 {occupancy.page.occupied}</Tag>
                  <Tag>
                    {occupancy.occupancy_known
                      ? `全范围空闲 ${occupancy.free}`
                      : `授权范围内可见占用 ${occupancy.visible.occupied} / 共 ${occupancy.total}`}
                  </Tag>
                  {!occupancy.occupancy_known && (
                    <Tag color="default">全范围物理占用未知</Tag>
                  )}
                  {!occupancy.physical_known && (
                    <Tag color="orange">未占用 ≠ 空库位：他人库存在此不可见</Tag>
                  )}
                </>
              )}
              {multi.length > 0 && <Tag color="blue">已选 {multi.length}</Tag>}
              {dragCode && (
                <Tag color="orange">
                  待确认移动 {dragCode} → Δ({dragDelta.x.toFixed(1)}, {dragDelta.y.toFixed(1)}) m
                </Tag>
              )}
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                滚轮缩放 · Shift/⌘ 多选 · 设计模式可拖动库位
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
                  坐标 {selected.x_m ?? '未知'}, {selected.y_m ?? '未知'} m<br />
                  层位 {selected.level_no ?? '地面'} ·
                  堆叠 {selected.stack ? `${selected.stack.max_layers} 层` : '无'}<br />
                  容量 {selected.capacity
                    ? `${selected.capacity} ${selected.capacity_uom ?? ''}` : '未知'}<br />
                  承重 {selected.max_weight ?? '未知'} · 混放 {selected.mixing}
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
                      冻结：{occupancyByCode.get(selected.code)!.held_by_uom
                        .map((row) => `${row.qty} ${row.uom}`).join('、') || '无'}
                    </Typography.Text>
                    <Typography.Text style={{ fontSize: 12 }}>
                      堆叠层占用：{(() => {
                        const fact = occupancyByCode.get(selected.code)!;
                        if (fact.stack_max_layers === null) return '无堆叠';
                        if (fact.stack_layers_occupied !== null) {
                          return `${fact.stack_layers_occupied} / ${fact.stack_max_layers}`;
                        }
                        // The physical count is withheld for every row; only the visible one
                        // is reported, so a change cannot reveal another owner's pallets.
                        return `未知（完整占用不可见）；可见 ${
                          fact.visible_stack_layers_occupied ?? 0} / ${fact.stack_max_layers}`;
                      })()}
                    </Typography.Text>
                    <Typography.Text style={{ fontSize: 12 }}>
                      物理占用：
                      {occupancyByCode.get(selected.code)!.physical_occupancy === 'unknown'
                        ? '未知（授权范围内无法证明）'
                        : occupancyByCode.get(selected.code)!.physical_occupancy === 'occupied'
                          ? '已占用' : '空闲'}
                    </Typography.Text>
                    <Typography.Text style={{ fontSize: 12 }}>
                      容量使用：{(() => {
                        const fact = occupancyByCode.get(selected.code)!;
                        if (!fact.capacity_known) return '未知（未声明容量）';
                        // A filtered view cannot claim the location is otherwise empty.
                        if (fact.capacity_usage_pct === null) {
                          return `未知（无法证明完整库存可见）；可见 ${
                            fact.visible_capacity_usage_pct ?? '—'}%`;
                        }
                        return `${fact.capacity_usage_pct}%`;
                      })()}
                    </Typography.Text>
                  </>
                )}
                <Button size="small" onClick={() => {
                  void generateLabels({ codes: [selected.code] }).then(() => setPanel('labels'));
                }}>
                  生成标签
                </Button>
              </Space>
            ) : (
              <EmptyState text="在画布或结构中选择一个库位" />
            )}
          </Card>
        </Col>
      </Row>

      <Tabs style={{ marginTop: 12 }} activeKey={panel}
        // The preview survives a tab switch: the undo/redo controls live in another tab and
        // clearing it here would silently discard the operator's confirmed plan.
        onChange={(key) => setPanel(key as Panel)}
        items={[
          { key: 'rack', label: '货架批量建模', children: (
            <Card size="small">
              <Form form={rackForm} name="rack" layout="inline" initialValues={{
                aisles: 10, racks_per_aisle: 20, levels_per_rack: 4, slots_per_level: 3,
                aisle_width_m: '3', rack_spacing_m: '0.2', rack_length_m: '2.4',
                rack_depth_m: '1.2', level_height_m: '1.8', start_x_m: '0', start_y_m: '0',
                capacity: '100', capacity_uom: 'EA', storage_mode: 'mixed',
                mixing: 'mixed', direction: 'x', start_index: 1, zone_code: 'A',
                location_code_template: '{zone}-A{aisle:02}-R{rack:02}-L{level}-S{slot}',
                aisle_code_template: '{zone}-A{aisle:02}',
                rack_code_template: 'R{rack:02}',
                pick_sequence: 0, access: 'ground',
              }}>
                {[['aisles', '巷道数'], ['racks_per_aisle', '每巷道货架'],
                  ['levels_per_rack', '货架层数'], ['slots_per_level', '每层库位'],
                  ['aisle_width_m', '巷道宽(m)'], ['rack_spacing_m', '货架间距(m)'],
                  ['rack_length_m', '货架长(m)'], ['rack_depth_m', '货架深(m)'],
                  ['level_height_m', '层高(m)'], ['start_x_m', '起始 X(m)'],
                  ['start_y_m', '起始 Y(m)'], ['start_index', '起始序号'],
                  ['capacity', '库位容量'], ['capacity_uom', '容量单位'],
                  ['max_weight', '承重(kg)'], ['zone_code', '库区编码'],
                  ['location_code_template', '库位编码模板'],
                  ['aisle_code_template', '巷道编码模板'],
                  ['rack_code_template', '货架编码模板'],
                ].map(([name, label]) => (
                  <Form.Item key={name} name={name} label={label}>
                    <Input style={{ width: 150 }} />
                  </Form.Item>
                ))}
                <Form.Item name="direction" label="排列方向">
                  <Select style={{ width: 110 }} options={[
                    { value: 'x', label: '沿 X' }, { value: 'y', label: '沿 Y' }]} />
                </Form.Item>
                <Form.Item name="storage_mode" label="存储模式">
                  <Select style={{ width: 110 }} options={[
                    { value: 'mixed', label: '混放' }, { value: 'random', label: '随机' },
                    { value: 'fixed', label: '固定' }]} />
                </Form.Item>
                <Form.Item name="mixing" label="混放规则">
                  <Select style={{ width: 130 }} options={[
                    { value: 'mixed', label: '不限' },
                    { value: 'single_sku', label: '单一物料' },
                    { value: 'single_batch', label: '单一批次' }]} />
                </Form.Item>
                <Form.Item name="access" label="作业方式">
                  <Select style={{ width: 120 }} options={[
                    { value: 'ground', label: '地堆/地面' }, { value: 'step', label: '需踏步' },
                    { value: 'forklift', label: '叉车' }]} />
                </Form.Item>
                <Space>
                  <Button disabled={!draftRegion || draftRegion.points.length === 0}
                    onClick={() => {
                      const points = draftRegion?.points ?? [];
                      if (points.length === 0) return;
                      const minX = Math.min(...points.map((point) => point.x));
                      const minY = Math.min(...points.map((point) => point.y));
                      rackForm.setFieldsValue({ start_x_m: String(minX),
                                                start_y_m: String(minY) });
                      message.success(`起点已设为区域的左上角 (${minX}, ${minY}) m`);
                    }}>
                    使用区域起点
                  </Button>
                  <Button type="primary" loading={busy}
                    onClick={() => void runPreview({ kind: 'rack_grid',
                      ...numeric(rackForm.getFieldsValue(), RACK_NUMERIC) })}>
                    服务端预览
                  </Button>
                  <Button disabled={!plan?.applicable} loading={busy}
                    onClick={() => void runApply({ kind: 'rack_grid',
                      ...numeric(rackForm.getFieldsValue(), RACK_NUMERIC) },
                                                   '库位已生成',
                                                   plan?.plan_digest)}>
                    应用
                  </Button>
                  <Button onClick={() => void runDraftWrite({
                    action: 'save', kind: 'rack_grid',
                    name: rackForm.getFieldValue('zone_code') ?? 'rack',
                    payload: rackForm.getFieldsValue() }, '草稿已保存')}>
                    保存草稿
                  </Button>
                </Space>
              </Form>
              <PlanResult plan={plan} />
            </Card>
          ) },
          { key: 'floor', label: '地堆区域', children: (
            <Card size="small">
              <Space style={{ marginBottom: 8 }} wrap>
                <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                  {draftRegion?.closed
                    ? `已绘制区域：${draftRegion.points.length} 点`
                    : '先用画布上的「画矩形」或「画多边形」绘制存储区域'}
                </Typography.Text>
                <Button size="small" disabled={!draftRegion?.closed}
                  onClick={() => { setDraftRegion(null); }}>
                  清除区域
                </Button>
              </Space>
              <Form form={floorForm} name="floor" layout="inline" initialValues={{
                area_x_m: '0', area_y_m: '0', width_m: '6', depth_m: '4',
                pallet_length_m: '1.2', pallet_width_m: '1.0', gap_m: '0.1',
                max_layers: 1, zone_code: 'FLOOR', capacity: '20', capacity_uom: 'EA',
              }}>
                {[['area_x_m', '区域 X(m)'], ['area_y_m', '区域 Y(m)'],
                  ['width_m', '区域宽(m)'], ['depth_m', '区域深(m)'],
                  ['pallet_length_m', '托盘长(m)'], ['pallet_width_m', '托盘宽(m)'],
                  ['gap_m', '间距(m)'], ['max_layers', '最大堆叠层'],
                  ['stack_max_weight', '堆叠总承重'], ['layer_weight_limit', '单层承重'],
                  ['capacity', '存储容量'], ['capacity_uom', '容量单位'],
                  ['zone_code', '库区编码'],
                ].map(([name, label]) => (
                  <Form.Item key={name} name={name} label={label}>
                    <Input style={{ width: 120 }} />
                  </Form.Item>
                ))}
                <Form.Item name="lane_spec" label="内部通道（x,y,长,宽；多行）">
                  <Input.TextArea rows={2} style={{ width: 240 }}
                    placeholder="1,0,0.6,4" />
                </Form.Item>
                <Space>
                  <Button type="primary" loading={busy} onClick={() => {
                    const values = floorForm.getFieldsValue();
                    const lanes = String(values.lane_spec ?? '').split('\n')
                      .map((line) => line.split(',').map((part) => part.trim()))
                      .filter((parts) => parts.length === 4)
                      .map(([x, y, length, width]) => ({ x_m: x, y_m: y,
                                                         length_m: length, width_m: width }));
                    void runPreview({
                      kind: 'floor_area',
                      boundary: boundaryFromRegion(draftRegion, values),
                      lanes,
                      pallet_length_m: values.pallet_length_m,
                      pallet_width_m: values.pallet_width_m,
                      gap_m: values.gap_m,
                      max_layers: Number(values.max_layers ?? 1),
                      stack_max_weight: values.stack_max_weight,
                      layer_weight_limit: values.layer_weight_limit,
                      capacity: values.capacity, capacity_uom: values.capacity_uom,
                      zone_code: values.zone_code,
                    });
                  }}>
                    服务端预览
                  </Button>
                  <Button disabled={!plan?.applicable} loading={busy} onClick={() => {
                    const values = floorForm.getFieldsValue();
                    const lanes = String(values.lane_spec ?? '').split('\n')
                      .map((line) => line.split(',').map((part) => part.trim()))
                      .filter((parts) => parts.length === 4)
                      .map(([x, y, length, width]) => ({ x_m: x, y_m: y,
                                                         length_m: length, width_m: width }));
                    void runApply({
                      kind: 'floor_area',
                      boundary: boundaryFromRegion(draftRegion, values),
                      lanes,
                      pallet_length_m: values.pallet_length_m,
                      pallet_width_m: values.pallet_width_m,
                      gap_m: values.gap_m,
                      max_layers: Number(values.max_layers ?? 1),
                      stack_max_weight: values.stack_max_weight,
                      layer_weight_limit: values.layer_weight_limit,
                      capacity: values.capacity, capacity_uom: values.capacity_uom,
                      zone_code: values.zone_code,
                    }, '地堆区域已生成', plan?.plan_digest);
                  }}>
                    应用
                  </Button>
                </Space>
              </Form>
              <PlanResult plan={plan} />
            </Card>
          ) },
          { key: 'multiple', label: '批量与复制', children: (
            <Card size="small">
              <Space direction="vertical" size={10} style={{ width: '100%' }}>
                <Space wrap>
                  <Typography.Text style={{ fontSize: 12 }}>
                    已选 {multi.length} 个库位
                    {dragCode ? `（含待移动 ${dragCode}）` : ''}
                  </Typography.Text>
                  <Button size="small" onClick={() => { setMulti([]); setDragCode(null); }}>
                    清空选择
                  </Button>
                </Space>
                <Form form={bulkForm} name="bulk" layout="inline" initialValues={{
                  storage_mode: '', access: '', capacity: '', max_weight: '',
                  pick_sequence: '',
                }}>
                  {[['capacity', '目标容量'], ['max_weight', '目标承重'],
                    ['pick_sequence', '拣货顺序']].map(([name, label]) => (
                    <Form.Item key={name} name={name} label={label}>
                      <Input style={{ width: 110 }} />
                    </Form.Item>
                  ))}
                  <Form.Item name="storage_mode" label="存储模式">
                    <Select style={{ width: 120 }} allowClear options={[
                      { value: 'mixed', label: '混放' }, { value: 'random', label: '随机' },
                      { value: 'fixed', label: '固定' }]} />
                  </Form.Item>
                  <Form.Item name="access" label="作业方式">
                    <Select style={{ width: 120 }} allowClear options={[
                      { value: 'ground', label: '地面' }, { value: 'step', label: '需踏步' },
                      { value: 'forklift', label: '叉车' }]} />
                  </Form.Item>
                </Form>
                <Space wrap>
                  <Button type="primary" loading={busy} disabled={multi.length === 0}
                    onClick={() => void previewBulk()}>
                    批量编辑预览
                  </Button>
                  <Button disabled={!plan?.applicable} loading={busy}
                    onClick={() => void applyBulk()}>
                    批量编辑应用
                  </Button>
                </Space>
                <Space wrap>
                  <Typography.Text style={{ fontSize: 12 }}>
                    复制源：{copySource ? `库区 ${copySource.code}` : '（先在结构树中点击库区）'}
                  </Typography.Text>
                  <Input value={copyTarget} placeholder="目标库区编码" style={{ width: 160 }}
                    onChange={(event) => setCopyTarget(event.target.value)} />
                  <Input value={copyX} placeholder="偏移 X(m)" style={{ width: 100 }}
                    onChange={(event) => setCopyX(event.target.value)} />
                  <Input value={copyY} placeholder="偏移 Y(m)" style={{ width: 100 }}
                    onChange={(event) => setCopyY(event.target.value)} />
                  <Button loading={busy} disabled={!copySource}
                    onClick={() => void previewCopy()}>
                    复制区域预览
                  </Button>
                  <Button disabled={!plan?.applicable} loading={busy}
                    onClick={() => void applyCopy()}>
                    应用复制
                  </Button>
                </Space>
                <PlanResult plan={plan} />
              </Space>
            </Card>
          ) },
          { key: 'excel', label: 'Excel 导入导出', children: (
            <Card size="small">
              <Space wrap style={{ marginBottom: 12 }}>
                <Button onClick={() => void downloadExcel('template')}>下载模板</Button>
                <Button onClick={() => void downloadExcel('export')}>导出当前配置</Button>
                <label>
                  <input type="file" accept=".xlsx" style={{ display: 'none' }}
                    id="designer-excel"
                    onChange={(event) => {
                      const file = event.target.files?.[0];
                      if (file) void uploadExcel(file);
                    }} />
                  <Button onClick={() => document.getElementById('designer-excel')?.click()}>
                    选择 .xlsx 预览
                  </Button>
                </label>
                <Button type="primary" disabled={!excelPreview?.applicable} loading={busy}
                  onClick={() => {
                    if (!excelPreview || !excelBase64) return;
                    void runApply({ kind: 'excel', content_base64: excelBase64,
                                    batch_digest: excelPreview.batch.plan_digest },
                                  '导入已应用', undefined);
                  }}>
                  应用到系统
                </Button>
              </Space>
              {excelPreview && (
                <>
                  <Space wrap>
                    <Tag color="green">新增 {excelPreview.counts.creates ?? 0}</Tag>
                    <Tag color="blue">更新 {excelPreview.counts.updates ?? 0}</Tag>
                    <Tag>未变化 {excelPreview.counts.unchanged ?? 0}</Tag>
                    <Tag color={excelPreview.conflicts.length ? 'red' : 'default'}>
                      阻断错误 {excelPreview.conflicts.length}
                    </Tag>
                    <Tag>计划 {excelPreview.batch.plan_digest.slice(0, 8)}（
                      {excelPreview.batch.rows} 行）</Tag>
                  </Space>
                  <Table size="small" style={{ marginTop: 8 }} rowKey="row"
                    pagination={{ pageSize: 6 }} dataSource={excelPreview.conflicts}
                    locale={{ emptyText: <EmptyState text="没有阻断性错误" /> }}
                    columns={[
                      { title: 'Excel 行', dataIndex: 'row', width: 90 },
                      { title: '编码', dataIndex: 'code', width: 200 },
                      { title: '错误', dataIndex: 'kind', width: 160 },
                      { title: '说明', dataIndex: 'message' },
                    ]} />
                </>
              )}
            </Card>
          ) },
          { key: 'dxf', label: 'CAD 底图', children: (
            <Card size="small">
              <Space wrap style={{ marginBottom: 8 }}>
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
                  options={[{ value: '1', label: '比例 1:1' }, { value: '2', label: '×2' },
                            { value: '0.5', label: '×0.5' }]} />
                <Select style={{ width: 120 }} value={dxfRotation} onChange={setDxfRotation}
                  options={[{ value: '0', label: '旋转 0°' }, { value: '90', label: '90°' },
                            { value: '180', label: '180°' }, { value: '270', label: '270°' }]} />
                <Input style={{ width: 90 }} value={dxfOrigin.x} placeholder="原点 X(m)"
                  onChange={(event) => setDxfOrigin((o) => ({ ...o, x: event.target.value }))} />
                <Input style={{ width: 90 }} value={dxfOrigin.y} placeholder="原点 Y(m)"
                  onChange={(event) => setDxfOrigin((o) => ({ ...o, y: event.target.value }))} />
                <Button size="small" onClick={() => {
                  if (!token) return;
                  void listBackgrounds(token, warehouseId).then((result) => {
                    const latest = result.backgrounds[0];
                    if (latest) {
                      setDxf(latest.payload);
                      message.success(`已重新加载底图 ${latest.name}`);
                    } else {
                      message.info('还没有保存的底图');
                    }
                  });
                }}>
                  重新加载已保存底图
                </Button>
              </Space>
              {dxf ? (
                <div>
                  <Space wrap>
                    <Tag>单位 {dxf.unit}</Tag>
                    <Tag>包围盒 {dxf.bounds.max_x} × {dxf.bounds.max_y} m</Tag>
                    <Tag color={dxf.truncated ? 'orange' : 'default'}>
                      {dxf.entities.length} 图元
                    </Tag>
                  </Space>
                  <div style={{ marginTop: 8 }}>
                    {dxf.layers.map((layer) => (
                      <Tag key={layer.name}
                        color={hiddenLayers.includes(layer.name) ? 'default' : 'blue'}
                        style={{ cursor: 'pointer' }}
                        onClick={() => setHiddenLayers((current) => current.includes(layer.name)
                          ? current.filter((item) => item !== layer.name)
                          : [...current, layer.name])}>
                        {layer.name}（{layer.entities}）
                      </Tag>
                    ))}
                  </div>
                  <Space style={{ marginTop: 8 }} wrap>
                    <Button size="small" onClick={() => {
                      // Start tracing straight away: the operator has the underlay in front of
                      // them and should not have to hunt for the drawing tool.
                      setPanel('floor');
                      setDrawMode('rect');
                      message.info('在地堆区域面板上绘制矩形，作为货架/地堆模板的边界');
                    }}>
                      在底图上描绘区域（画布）
                    </Button>
                    <Button size="small" onClick={() => {
                      // The drawn region becomes a design draft region, not a business object.
                      setPanel('floor');
                      message.info('已切换到底图区域：在画布上描绘后使用地堆模板');
                    }}>
                      使用选中区域
                    </Button>
                  </Space>
                  <Typography.Paragraph type="secondary"
                    style={{ fontSize: 12, marginTop: 8 }}>
                    比例、原点与旋转即时作用在已加载的底图上；底图本身不会创建任何库位，
                    必须描绘区域并应用生成模板后才产生真实资源。
                  </Typography.Paragraph>
                </div>
              ) : (
                <EmptyState text="上传 DXF 后可作为底图校准并在其上描绘区域" />
              )}
            </Card>
          ) },
          { key: 'drafts', label: '草稿', children: (
            <Card size="small">
              <Space style={{ marginBottom: 8 }} wrap>
                <Button size="small" disabled={previewIndex === 0} onClick={() => {
                  const previous = previewIndex - 1;
                  setPreviewIndex(previous);
                  setPlan(previewHistory[previous] ?? null);
                }}>
                  撤销预览
                </Button>
                <Button size="small" disabled={previewIndex >= previewHistory.length - 1}
                  onClick={() => {
                    const next = previewIndex + 1;
                    setPreviewIndex(next);
                    setPlan(previewHistory[next] ?? null);
                  }}>
                  重做
                </Button>
                <Button size="small" disabled={!plan} onClick={() => setPlan(null)}>
                  取消当前预览
                </Button>
                <Button size="small" onClick={() => {
                  if (!token) return;
                  void listDrafts(token, warehouseId).then((result) => {
                    setDrafts(result.drafts);
                    message.success('草稿列表已刷新');
                  });
                }}>
                  刷新列表
                </Button>
              </Space>
              <Table size="small" rowKey="id" dataSource={drafts} pagination={{ pageSize: 6 }}
                locale={{ emptyText: <EmptyState text="还没有保存的草稿" /> }}
                columns={[
                  { title: '编号', dataIndex: 'id', width: 70 },
                  { title: '类型', dataIndex: 'kind', width: 120 },
                  { title: '名称', dataIndex: 'name' },
                  { title: '状态', render: (_, row) => <StatusTag state={row.status} /> },
                  { title: '操作', render: (_, row) => (
                    <Space size={2}>
                      <Button size="small" type="link" onClick={() => {
                        if (!token) return;
                        void getDraft(token, row.id).then(({ draft }) => {
                          const payload = draft.payload as Record<string, unknown>;
                          if (draft.kind === 'rack_grid') rackForm.setFieldsValue(payload);
                          if (draft.kind === 'floor_area') floorForm.setFieldsValue(payload);
                          setPanel(draft.kind === 'floor_area' ? 'floor' : 'rack');
                          message.success('草稿已恢复到表单，可预览后再应用');
                        });
                      }}>
                        恢复
                      </Button>
                      <Button size="small" type="link" danger
                        onClick={() => void runDraftWrite({ action: 'discard',
                                                            draft_id: row.id },
                                                           '草稿已丢弃')}>
                        丢弃
                      </Button>
                    </Space>
                  ) },
                ]} />
            </Card>
          ) },
          { key: 'labels', label: '库位标签', children: (
            <Card size="small">
              <Space style={{ marginBottom: 8 }} wrap>
                <Button disabled={multi.length === 0}
                  onClick={() => void generateLabels({ codes: multi.map((row) => row.code) })}>
                  选中库位（{multi.length}）
                </Button>
                <Button disabled={!filter.zoneId}
                  onClick={() => void generateLabels({ zoneId: filter.zoneId })}>
                  当前库区整批
                </Button>
                <Button disabled={!filter.rackId}
                  onClick={() => void generateLabels({ rackId: filter.rackId })}>
                  当前货架整批
                </Button>
                <Button disabled={selected === null}
                  onClick={() => selected && void generateLabels({ codes: [selected.code] })}>
                  当前库位
                </Button>
                <Button onClick={() => window.print()}>打印</Button>
              </Space>
              {labels.length === 0 ? (
                <EmptyState text="选择库位、库区或货架后生成 Code 128 标签" />
              ) : (
                <Space wrap>
                  {labels.map((label) => (
                    <div key={label.code} style={{ border: '1px solid #eee', padding: 6,
                                                   textAlign: 'center' }}>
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

/**
 * Form inputs are strings; the contract declares counts and ids as integers. Converting here
 * keeps the *contract* strict instead of loosening it to accept whatever a form produced.
 */
const RACK_NUMERIC = ['aisles', 'racks_per_aisle', 'levels_per_rack', 'slots_per_level',
  'start_index'] as const;

function numeric(values: Record<string, unknown>, keys: readonly string[]) {
  const out: Record<string, unknown> = { ...values };
  for (const key of keys) {
    const value = out[key];
    if (typeof value === 'string' && value.trim() !== '') {
      const parsed = Number(value);
      if (Number.isFinite(parsed)) out[key] = parsed;
    }
  }
  return out;
}

/**
 * The drawn region as a polygon boundary. A rectangle drawn by dragging is two corners, so it is
 * expanded to its four corners here; a traced polygon is used as-is.
 */
function boundaryFromRegion(region: Region | null,
                            fallback: Record<string, unknown>): string[][] {
  if (!region || region.points.length === 0) return rectangle(fallback);
  if (region.points.length === 2) {
    const [a, b] = region.points as [Point, Point];
    return [[a.x, a.y], [b.x, a.y], [b.x, b.y], [a.x, b.y]]
      .map(([x, y]) => [String(x), String(y)]);
  }
  return region.points.map((point) => [String(point.x), String(point.y)]);
}

function rectangle(values: Record<string, unknown>): string[][] {
  const x0 = Number(values.area_x_m ?? 0);
  const y0 = Number(values.area_y_m ?? 0);
  const width = Number(values.width_m ?? 6);
  const depth = Number(values.depth_m ?? 4);
  return [[x0, y0], [x0 + width, y0], [x0 + width, y0 + depth], [x0, y0 + depth]]
    .map(([x, y]) => [String(x), String(y)]);
}

async function fileToBase64(file: File): Promise<string> {
  const buffer = new Uint8Array(await file.arrayBuffer());
  let binary = '';
  for (const byte of buffer) binary += String.fromCharCode(byte);
  return btoa(binary);
}

function saveBlob(base64: string, filename: string) {
  const bytes = Uint8Array.from(atob(base64), (char) => char.charCodeAt(0));
  const url = URL.createObjectURL(new Blob([bytes], {
    type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' }));
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  link.click();
  URL.revokeObjectURL(url);
}

function PlanResult({ plan }: { plan: DesignerPlan | null }) {
  if (!plan) return null;
  return (
    <div style={{ marginTop: 12 }}>
      <Space wrap>
        {Object.entries(plan.counts).map(([key, value]) => (
          <Statistic key={key} title={key} value={value as number}
            valueStyle={{ fontSize: 16 }} style={{ minWidth: 90 }} />
        ))}
        <Tag color={plan.applicable ? 'green' : 'red'}>
          {plan.applicable ? '可应用' : `${plan.conflicts.length} 个冲突`}
        </Tag>
        {plan.plan_digest && <Tag>预览 {plan.plan_digest.slice(0, 8)}</Tag>}
      </Space>
      {plan.conflicts.length > 0 && (
        <Table size="small" style={{ marginTop: 8 }}
          rowKey={(row) => `${row.kind}-${row.code ?? row.message}`}
          pagination={{ pageSize: 5 }} dataSource={plan.conflicts}
          columns={[
            { title: '类型', dataIndex: 'kind', width: 170 },
            { title: '编码', dataIndex: 'code', width: 210 },
            { title: '说明', dataIndex: 'message' },
          ]} />
      )}
    </div>
  );
}

export default DesignerPage;
