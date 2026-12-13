import {
  Alert, Button, Card, Descriptions, Drawer, Form, Input, Menu, Popconfirm, Select, Space,
  Switch, Table, Tag, Typography, message,
} from 'antd';
import { useEffect, useMemo, useRef, useState } from 'react';
import { useSession } from '../../app/session-context';
import { readCapability, useSubmission, type SubmissionOutcome } from '../../api/submission';
import { exportMasterDataCsv, loadMasterDataByIds, loadMasterDataPage, previewImpact }
  from '../../api/config';
import { describeError } from '../../api/errors';
import { Page } from '../../components/Page';
import { StatusTag } from '../../components/StatusTag';
import { EmptyState } from '../../components/EmptyState';
import { Quantity } from '../../components/Quantity';
import { buildEntities, type ColumnDef, type EntityDef, type FormField } from './entities';
import { useLookups } from './lookups';

type Row = Record<string, unknown>;

function cell(row: Row, column: ColumnDef) {
  const raw = row[column.key];
  if (column.kind === 'flag') return raw ? <Tag color="green">是</Tag> : <Tag>否</Tag>;
  if (column.kind === 'state') {
    return <StatusTag state={raw === null || raw === undefined ? null : String(raw)} />;
  }
  if (column.kind === 'dec') {
    return <Quantity value={raw === null || raw === undefined ? null : String(raw)} />;
  }
  if (raw === null || raw === undefined || raw === '') {
    return <Typography.Text type="secondary">—</Typography.Text>;
  }
  const text = Array.isArray(raw) ? (raw.length ? raw.join(', ') : '—') : String(raw);
  return text;
}

function formValue(field: FormField, row: Row): unknown {
  const raw = row[field.name];
  if (raw === undefined || raw === null || raw === '') return undefined;
  if (field.kind === 'select') {
    const match = (field.options ?? []).find(
      (option) => option.code === raw || String(option.value) === String(raw),
    );
    return match?.value ?? undefined;
  }
  if (field.kind === 'flag') return Boolean(raw);
  if (Array.isArray(raw)) return raw.join(', ');
  return raw;
}

export function MasterDataPage() {
  const { token, can } = useSession();
  const [refreshKey, setRefreshKey] = useState(0);
  const lookups = useLookups(true, refreshKey);
  const entities = useMemo(() => buildEntities(lookups), [lookups]);
  const [activeKey, setActiveKey] = useState<string>('owner');
  const [rows, setRows] = useState<Row[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const pageSize = 30;
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [search, setSearch] = useState('');
  // Selection survives paging and searching: an operator assembling a batch across thirty-row
  // pages cannot be expected to keep it in their head. The keys are ids; the *labels* shown in
  // the read-back come from the server, never from this cached list.
  // Selection identity is the database id, not a label: ids of structural entities are their
  // own column and a product's label is its SKU, so a code string is not a stable identity.
  const [selectedKeys, setSelectedKeys] = useState<string[]>([]);
  const [missingIds, setMissingIds] = useState<number[]>([]);
  const [readBack, setReadBack] = useState<Row[] | null>(null);
  const [exporting, setExporting] = useState(false);
  const [creating, setCreating] = useState(false);
  const [editing, setEditing] = useState<Row | null>(null);
  const [detail, setDetail] = useState<Row | null>(null);
  const [form] = Form.useForm();
  const [editForm] = Form.useForm();
  // One submission lifecycle per screen: a double click cannot become two business commands.
  const submit = useSubmission();

  const active = entities.find((entity) => entity.key === activeKey) ?? entities[0]!;

  // Which load is current. Switching entity fires a new request while the previous one may
  // still be in flight; without this counter the slower (older) answer would overwrite the
  // new entity's table - the screen would show another entity's rows under these columns.
  const loadSeq = useRef(0);

  const load = async (entity: EntityDef) => {
    if (!token) return;
    const seq = ++loadSeq.current;
    setLoading(true);
    setError(null);
    try {
      if (entity.query) {
        // Server-side paging: filter, count and page in SQL — a 2400-location warehouse must
        // not be loaded into the browser to show thirty rows.
        const result = await loadMasterDataPage(token, {
          entity: entity.query, search: search.trim() || undefined,
          warehouseId: entity.query === 'location' || entity.query === 'zone'
            ? null : undefined,
          offset: (page - 1) * pageSize, limit: pageSize,
        });
        if (seq !== loadSeq.current) return;
        setRows((result.result.rows ?? []) as Row[]);
        setTotal(result.result.total ?? 0);
        return;
      }
      const response = await readCapability(token, entity.capability, entity.list);
      if (seq !== loadSeq.current) return;   // a newer request owns the table now
      const payload = response.result as Record<string, unknown>;
      const nested = payload.result as Record<string, unknown> | undefined;
      const rowsValue = payload[entity.rowsKey] ?? nested?.[entity.rowsKey];
      setRows((rowsValue as Row[] | undefined) ?? []);
      setTotal((rowsValue as Row[] | undefined)?.length ?? 0);
    } catch (cause) {
      if (seq !== loadSeq.current) return;
      setError(describeError(cause));
      setRows([]);
    } finally {
      if (seq === loadSeq.current) setLoading(false);
    }
  };

  useEffect(() => { setPage(1); }, [activeKey, search]);

  /** Resolve the selected ids from the server: a read-back, not a copy of what was on screen. */
  /** Every selected id is re-read from the server, including the ones on other pages. */
  const readSelected = async () => {
    if (!token || !active.query || selectedKeys.length === 0) return;
    try {
      const answer = await loadMasterDataByIds(token, {
        entity: active.query, ids: selectedKeys.map(Number),
      });
      setReadBack(answer.result.rows as unknown as Row[]);
      setMissingIds(answer.result.missing ?? []);
    } catch (cause) {
      setError(describeError(cause));
    }
  };

  /** Export the filtered, authorised range — every page of it, not the visible one. */
  const exportRange = async () => {
    if (!token || !active.query) return;
    setExporting(true);
    try {
      const result = await exportMasterDataCsv(token, {
        entity: active.query, search: search.trim() || undefined,
        warehouseId: active.query === 'location' || active.query === 'zone' ? null : undefined,
      });
      const blob = new Blob([result.csv], { type: 'text/csv;charset=utf-8' });
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = `${active.query}-${result.rows}.csv`;
      document.body.appendChild(link);
      link.click();
      link.remove();
      URL.revokeObjectURL(url);
      message.success(`已导出 ${result.rows} 条（筛选范围内全部）`);
    } catch (cause) {
      setError(describeError(cause));
    } finally {
      setExporting(false);
    }
  };

  useEffect(() => {
    void load(active);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeKey, token, refreshKey, page, search]);

  // A settled submission (recovered after an unknown outcome) must re-read the real facts
  // instead of leaving the screen on what it showed when the response was lost.
  useEffect(() => {
    const handler = () => setRefreshKey((value) => value + 1);
    window.addEventListener('ffwms:reload', handler);
    return () => window.removeEventListener('ffwms:reload', handler);
  }, []);

  const filtered = useMemo(() => {
    if (!search.trim()) return rows;
    const needle = search.trim().toLowerCase();
    return rows.filter((row) =>
      active.searchKeys.some((key) => String(row[key] ?? '').toLowerCase().includes(needle)),
    );
  }, [rows, search, active.searchKeys]);

  function payloadFrom(values: Record<string, unknown>, fields: FormField[], row?: Row) {
    const payload: Record<string, unknown> = {};
    for (const field of fields) {
      if (!values[field.name] && values[field.name] !== false) continue;
      const raw = values[field.name];
      if (field.name === 'can_hold' && typeof raw === 'string') {
        payload.can_hold = raw.split(',').map((item) => item.trim()).filter(Boolean);
        continue;
      }
      if (field.kind === 'flag') {
        payload[field.name] = Boolean(raw);
        continue;
      }
      if (field.kind === 'number') {
        payload[field.name] = Number(raw);
        continue;
      }
      if (field.kind === 'select' && field.valueKind === 'code') {
        const option = (field.options ?? []).find((item) => item.value === raw);
        payload[field.name] = option?.code ?? raw;
        continue;
      }
      payload[field.name] = raw;
    }
    if (row) {
      // The identifier is never editable: it is how the row is found and how history points at
      // it. Structure entities use their code, products their id.
      if (active.identity === 'product_id') payload.product_id = row.id;
      else payload.code = row.code;
    }
    return payload;
  }

  /** Report a submission without inventing an outcome the server never confirmed. */
  function report(outcome: SubmissionOutcome, okText: string): boolean {
    if (outcome.kind === 'done') {
      message.success(okText);
      return true;
    }
    if (outcome.kind === 'duplicate') return false;
    if (outcome.kind === 'unknown') {
      setError('提交结果未确认（网络中断）。已保留本次提交，请在上方提示条查询后再决定是否重试。');
      return false;
    }
    setError(describeError(outcome.error));
    return false;
  }

  async function create(values: Record<string, unknown>) {
    if (!token) return;
    const payload: Record<string, unknown> = { action: 'create' };
    if (['site', 'warehouse', 'zone', 'location', 'location_type', 'owner', 'uom']
      .includes(active.key)) {
      payload.entity = active.key;
    }
    Object.assign(payload, payloadFrom(values, active.fields));
    setError(null);
    const outcome = await submit.write(active.capability, payload);
    if (!report(outcome, '创建成功')) return;
    setCreating(false);
    form.resetFields();
    setRefreshKey((value) => value + 1);
  }

  /**
   * Fields whose change can make existing stock, capacity or an open task illegal. They are
   * previewed first, and the write carries the digest of that preview (P0007 review §1).
   */
  const PROTECTED_FIELDS: Record<string, string[]> = {
    zone: ['kind', 'mixing'],
    location: ['kind', 'mixing', 'access', 'capacity', 'capacity_uom', 'max_weight'],
    product: ['unit_net_weight_kg', 'unit_volume_l', 'category'],
    hu_type: ['mixing_policy', 'can_hold', 'max_weight_kg', 'capacity_l'],
    location_type: ['kind', 'allocatable'],
  };

  async function saveEdit(values: Record<string, unknown>) {
    if (!token || !editing) return;
    const action = active.actions.find((item) => item.key === 'update');
    if (!action) return;
    const payload = { ...action.payload(editing), ...payloadFrom(values, active.editFields ?? []) };
    setError(null);

    const protectedNames = PROTECTED_FIELDS[active.key] ?? [];
    const changes: Record<string, unknown> = {};
    for (const name of protectedNames) {
      if (payload[name] !== undefined && String(payload[name]) !== String(editing[name] ?? '')) {
        changes[name] = payload[name];
      }
    }
    if (Object.keys(changes).length > 0) {
      // Preview against the facts standing there now; a blocker stops the save with the reason
      // instead of letting the server refuse it after the operator has moved on. The guard's
      // entity names are not the screen's tab keys (hu_type / location_type differ).
      const entity = active.key === 'product' ? 'product'
        : active.key === 'hu_type' ? 'hu_type'
          : active.key === 'location_type' ? 'location_type' : active.key;
      const recordId = Number(editing.id ?? editing.product_id);
      const impact = await previewImpact(token, entity, recordId, changes)
        .catch((cause) => { setError(describeError(cause)); return null; });
      if (!impact) return;
      const result = impact.result;
      if (!result.allowed) {
        setError(`该项修改会影响现存库存或未完成任务：${result.blockers
          .map((item) => item.detail).join('；')}`);
        return;
      }
      payload.impact_digest = result.digest;
    }

    const outcome = await submit.write(active.capability, payload);
    if (!report(outcome, '已保存')) return;
    setEditing(null);
    editForm.resetFields();
    setRefreshKey((value) => value + 1);
  }

  async function runAction(entity: EntityDef, row: Row, key: string) {
    if (!token) return;
    const action = entity.actions.find((item) => item.key === key);
    if (!action) return;
    setError(null);
    const outcome = await submit.write(entity.capability, action.payload(row));
    if (!report(outcome, `${action.label}成功`)) return;
    setRefreshKey((value) => value + 1);
  }

  // Reading master data needs `masterdata.read` only; a read-only account browses and exports
  // exactly the records its scope covers. Missing `masterdata.write` removes the write
  // affordances below, not the table itself.
  const canWrite = can('masterdata.write') || active.capability === 'CAP-HU-008';

  const columns = [
    ...active.columns.map((column) => ({
      title: column.title,
      key: column.key,
      render: (_: unknown, row: Row) => cell(row, column),
    })),
    ...(canWrite ? [{
      title: '操作',
      key: 'actions',
      width: 230,
      render: (_: unknown, row: Row) => (
        <Space size={2} wrap>
          <Button size="small" type="link" onClick={() => setDetail(row)}>详情</Button>
          {active.actions.some((item) => item.key === 'update' || item.key === 'flags') && (
            <Button size="small" type="link" onClick={() => {
              setEditing(row);
              editForm.resetFields();
              editForm.setFieldsValue(
                Object.fromEntries((active.editFields ?? [])
                  .map((field) => [field.name, formValue(field, row)])),
              );
            }}>
              编辑
            </Button>
          )}
          {active.actions
            .filter((item) => item.key !== 'update' && item.key !== 'flags'
              && (item.visible ? item.visible(row) : true))
            .map((item) =>
              item.danger ? (
                <Popconfirm
                  key={item.key}
                  title={`${item.label}：${identityOf(row)}`}
                  description="该操作会改变该主数据的可用状态，且保留历史引用。"
                  onConfirm={() => void runAction(active, row, item.key)}
                >
                  <Button size="small" type="link" danger>{item.label}</Button>
                </Popconfirm>
              ) : (
                <Button key={item.key} size="small" type="link"
                  onClick={() => void runAction(active, row, item.key)}>
                  {item.label}
                </Button>
              ),
            )}
        </Space>
      ),
    }] : []),
  ];

  const identityOf = (row: Row): string => {
    if (active.identityLabel) return active.identityLabel(row);
    if (active.identity === 'product_id') return String(row.id ?? '');
    return String(row.code ?? '');
  };

  const detailFields = [
    { label: '标识', value: identityOf(detail ?? {}) },
    ...active.columns.map((column) => ({
      label: column.title,
      value: cell(detail ?? {}, column),
    })),
  ];

  return (
    <Page title="主数据" breadcrumb={['主数据']}
      description="维护仓库结构、业务主体、物料与物流单元。每类数据有自己的生命周期动作，保存时由系统重新校验权限与业务约束。"
      extra={<Button onClick={() => void load(active)}>刷新</Button>}>
      <Drawer open={Boolean(readBack)} width={520} title="已选数据（来自系统的实时回读）"
        onClose={() => setReadBack(null)}>
        <Typography.Paragraph type="secondary" style={{ fontSize: 12 }}>
          选择可以跨页累积；下面的内容是按编号重新读取的结果，不是页面上缓存的文字。
        </Typography.Paragraph>
        <Typography.Paragraph style={{ fontSize: 12, marginBottom: 8 }}>
          已从系统重新读取 {readBack?.length ?? 0} 项
          {missingIds.length > 0 ? `，${missingIds.length} 项不可读` : '，全部可读'}
        </Typography.Paragraph>
        {missingIds.length > 0 && (
          <Alert type="warning" showIcon style={{ marginBottom: 8 }}
            message={`${missingIds.length} 项未读到（已删除或超出你的可见范围）`}
            description={`编号：${missingIds.join('、')}`} />
        )}
        <Table size="small" rowKey={(row) => identityOf(row)} pagination={false}
          dataSource={readBack ?? []}
          columns={[
            { title: '代码', dataIndex: 'code', width: 180 },
            { title: '名称', dataIndex: 'name' },
            { title: '归属仓库', dataIndex: 'warehouse_id', width: 100,
              render: (value: number | undefined) => value ?? '—' },
            { title: '状态', dataIndex: 'active', width: 80,
              render: (value: boolean) => <Tag color={value ? 'green' : 'default'}>
                {value ? '启用' : '停用'}</Tag> },
          ]}
          locale={{ emptyText: <EmptyState text="所选项不在当前页，请回到对应页再查看" /> }} />
      </Drawer>
      <div style={{ display: 'flex', gap: 16, alignItems: 'flex-start' }}>
        <Menu
          id="masterdata-menu"
          mode="inline"
          style={{ width: 190, flex: '0 0 auto', background: '#fff', borderInlineEnd: '1px solid #eee' }}
          selectedKeys={[activeKey]}
          onClick={({ key }) => { setActiveKey(key); setSearch(''); }}
          items={entities.map((entity) => ({ key: entity.key, label: entity.title }))}
        />
        <div style={{ flex: 1, minWidth: 0 }}>
          <div className="ffwms-toolbar">
            <Input.Search allowClear placeholder="搜索代码 / 名称" style={{ width: 260 }}
              onChange={(event) => setSearch(event.target.value)} />
            {canWrite && (
              <Button type="primary" onClick={() => { setCreating(true); form.resetFields(); }}>
                新建{active.title}
              </Button>
            )}
            {!canWrite && (
              <Tag color="default">只读：没有维护该主数据的权限</Tag>
            )}
            <Tag>{active.query ? total : filtered.length} 条</Tag>
            {selectedKeys.length > 0 && (
              <Button onClick={() => void readSelected()}>
                查看已选 {selectedKeys.length} 项
              </Button>
            )}
            {active.query && (
              <Button loading={exporting} onClick={() => void exportRange()}>
                导出当前范围
              </Button>
            )}
          </div>
          {active.note && (
            <Typography.Paragraph type="secondary" style={{ fontSize: 12 }}>
              {active.note}
            </Typography.Paragraph>
          )}
          {error && <Alert type="error" showIcon message={error} style={{ marginBottom: 12 }} />}
          <Table
            size="small"
            rowKey={(row) => String(row.id ?? identityOf(row))}
            rowSelection={active.query ? {
              selectedRowKeys: selectedKeys as unknown as React.Key[],
              preserveSelectedRowKeys: true,
              onChange: (keys) => setSelectedKeys(keys.map(String)),
            } : undefined}
            loading={loading}
            dataSource={active.query ? rows : filtered}
            columns={columns}
            pagination={active.query ? {
              current: page, pageSize, total, showSizeChanger: false,
              onChange: (next) => setPage(next),
              showTotal: (count) => `共 ${count} 条（已按筛选条件统计）`,
            } : { pageSize: 20, showSizeChanger: false, hideOnSinglePage: true }}
            locale={{ emptyText: <EmptyState text={`还没有${active.title}数据`} /> }}
          />
        </div>
      </div>

      <Drawer title={`新建${active.title}`} open={creating} onClose={() => setCreating(false)}
        width={460} destroyOnClose>
        <Form form={form} layout="vertical" onFinish={(values) => void create(values as Record<string, unknown>)}>
          {active.fields.map((field) => (
            <Form.Item key={field.name} name={field.name} label={field.label} extra={field.help}
              valuePropName={field.kind === 'flag' ? 'checked' : undefined}
              rules={field.required ? [{ required: true, message: `请填写${field.label}` }] : []}>
              {fieldControl(field)}
            </Form.Item>
          ))}
          <Button type="primary" htmlType="submit" block loading={submit.busy}>创建</Button>
        </Form>
      </Drawer>

      <Drawer title={`编辑${active.title} · ${String(editing?.code ?? editing?.sku ?? '')}`}
        open={editing !== null} onClose={() => setEditing(null)} width={460} destroyOnClose>
        {editing && (
          <Form form={editForm} layout="vertical" onFinish={(values) => void saveEdit(values as Record<string, unknown>)}>
            <Descriptions size="small" column={1} style={{ marginBottom: 12 }}>
              <Descriptions.Item label="标识">
                {identityOf(editing)}
              </Descriptions.Item>
              <Descriptions.Item label="说明">
                标识不可修改：历史业务与库存身份都指向它。
              </Descriptions.Item>
            </Descriptions>
            {(active.editFields ?? []).map((field) => (
              <Form.Item key={field.name} name={field.name} label={field.label} extra={field.help}
                valuePropName={field.kind === 'flag' ? 'checked' : undefined}>
                {fieldControl(field)}
              </Form.Item>
            ))}
            <Button type="primary" htmlType="submit" block loading={submit.busy}>保存</Button>
          </Form>
        )}
      </Drawer>

      <Drawer title={`${active.title}详情`} open={detail !== null} onClose={() => setDetail(null)}
        width={420} destroyOnClose>
        {detail && (
          <Card variant="outlined">
            <Descriptions size="small" column={1} bordered>
              {detailFields.map((item) => (
                <Descriptions.Item key={item.label} label={item.label}>{item.value}</Descriptions.Item>
              ))}
            </Descriptions>
          </Card>
        )}
      </Drawer>
    </Page>
  );
}

function fieldControl(field: FormField) {
  if (field.kind === 'select') {
    return (
      <Select showSearch optionFilterProp="label" allowClear
        options={(field.options ?? []).map((option) => ({
          value: option.value,
          label: option.label,
        }))} />
    );
  }
  if (field.kind === 'flag') return <Switch />;
  return <Input placeholder={field.help} />;
}
