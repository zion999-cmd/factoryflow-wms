import {
  Alert, Button, Card, Descriptions, Drawer, Form, Input, Menu, Popconfirm, Select, Space,
  Switch, Table, Tag, Typography, message,
} from 'antd';
import { useEffect, useMemo, useState } from 'react';
import { useSession } from '../../app/session-context';
import { callCapability } from '../../api/client';
import { describeError } from '../../api/errors';
import { useSubmission, type SubmissionOutcome } from '../../api/submission';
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
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [search, setSearch] = useState('');
  const [creating, setCreating] = useState(false);
  const [editing, setEditing] = useState<Row | null>(null);
  const [detail, setDetail] = useState<Row | null>(null);
  const [form] = Form.useForm();
  const [editForm] = Form.useForm();
  // One submission lifecycle per screen: a double click cannot become two business commands.
  const submit = useSubmission();

  const active = entities.find((entity) => entity.key === activeKey) ?? entities[0]!;

  const load = async (entity: EntityDef) => {
    if (!token) return;
    setLoading(true);
    setError(null);
    try {
      const response = await callCapability<Record<string, unknown>>(token, entity.capability, entity.list);
      const payload = response.result as Record<string, unknown>;
      const nested = payload.result as Record<string, unknown> | undefined;
      const rowsValue = payload[entity.rowsKey] ?? nested?.[entity.rowsKey];
      setRows((rowsValue as Row[] | undefined) ?? []);
    } catch (cause) {
      setError(describeError(cause));
      setRows([]);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void load(active);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeKey, token, refreshKey]);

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
      setError('提交结果未知（网络中断）。已保留命令引用，请在上方提示条查询后再决定是否重试。');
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

  async function saveEdit(values: Record<string, unknown>) {
    if (!token || !editing) return;
    const action = active.actions.find((item) => item.key === 'update');
    if (!action) return;
    const payload = { ...action.payload(editing), ...payloadFrom(values, active.editFields ?? []) };
    setError(null);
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

  const columns = [
    ...active.columns.map((column) => ({
      title: column.title,
      key: column.key,
      render: (_: unknown, row: Row) => cell(row, column),
    })),
    {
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
                  title={`${item.label}：${String(row.code ?? row.sku ?? row.id)}`}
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
    },
  ];

  if (!can('masterdata.write') && active.capability !== 'CAP-HU-008') {
    return (
      <Page title="主数据">
        <Alert type="warning" showIcon message="当前账号没有对应主数据权限，无法维护。" />
      </Page>
    );
  }

  const detailFields = [
    { label: '标识', value: String(active.identity === 'product_id' ? detail?.id : detail?.code) },
    ...active.columns.map((column) => ({
      label: column.title,
      value: cell(detail ?? {}, column),
    })),
  ];

  return (
    <Page title="主数据" breadcrumb={['主数据']}
      description="维护仓库结构、业务主体、物料与物流单元。每个实体使用它自己的契约与生命周期动作，服务端重新校验权限与业务约束。"
      extra={<Button onClick={() => void load(active)}>刷新</Button>}>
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
            <Button type="primary" onClick={() => { setCreating(true); form.resetFields(); }}>
              新建{active.title}
            </Button>
            <Tag>{filtered.length} 条</Tag>
          </div>
          {active.note && (
            <Typography.Paragraph type="secondary" style={{ fontSize: 12 }}>
              {active.note}
            </Typography.Paragraph>
          )}
          {error && <Alert type="error" showIcon message={error} style={{ marginBottom: 12 }} />}
          <Table
            size="small"
            rowKey={(row) => String(row.code ?? row.id ?? '')}
            loading={loading}
            dataSource={filtered}
            columns={columns}
            pagination={{ pageSize: 20, showSizeChanger: false, hideOnSinglePage: true }}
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
                {String(active.identity === 'product_id' ? editing.id : editing.code)}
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
