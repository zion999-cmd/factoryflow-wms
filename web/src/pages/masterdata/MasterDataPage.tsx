import { Alert, Button, Drawer, Form, Input, Menu, Select, Space, Switch, Table, Tag, Typography, message } from 'antd';
import { useEffect, useMemo, useState } from 'react';
import { useSession } from '../../app/session-context';
import { callCapability } from '../../api/client';
import { describeError } from '../../api/errors';
import { newCommandRef } from '../../api/commands';
import { Page } from '../../components/Page';
import { StatusTag } from '../../components/StatusTag';
import { EmptyState } from '../../components/EmptyState';
import { Quantity } from '../../components/Quantity';
import { buildEntities, type EntityDef, type FormField } from './entities';
import { useLookups } from './lookups';

type Row = Record<string, unknown>;

function value(row: Row, key: string): unknown {
  return row[key];
}

function cell(row: Row, column: { key: string; kind?: string }) {
  const raw = value(row, column.key);
  if (column.kind === 'flag') return raw ? <Tag color="green">是</Tag> : <Tag>否</Tag>;
  if (column.kind === 'state') return <StatusTag state={raw === null || raw === undefined ? null : String(raw)} />;
  if (column.kind === 'dec') return <Quantity value={raw === null || raw === undefined ? null : String(raw)} />;
  if (raw === null || raw === undefined || raw === '') return <Typography.Text type="secondary">—</Typography.Text>;
  if (Array.isArray(raw)) return raw.length ? raw.join(', ') : <Typography.Text type="secondary">—</Typography.Text>;
  return String(raw);
}

function fieldControl(field: FormField) {
  if (field.kind === 'select') {
    return (
      <Select
        showSearch
        optionFilterProp="label"
        allowClear
        options={(field.options ?? []).map((option) => ({
          value: option.value,
          label: option.label,
        }))}
      />
    );
  }
  return <Input placeholder={field.help} />;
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

  const active = entities.find((entity) => entity.key === activeKey) ?? entities[0]!;

  const load = async (entity: EntityDef) => {
    if (!token) return;
    setLoading(true);
    setError(null);
    try {
      const response = await callCapability<Record<string, unknown>>(token, entity.capability, entity.list);
      // Handlers answer either flat ({rows: [...]}) or wrapped ({result: {...}}): read both
      // so a new capability cannot silently render an empty table.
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
  }, [activeKey, token]);

  const filtered = useMemo(() => {
    if (!search.trim()) return rows;
    const needle = search.trim().toLowerCase();
    return rows.filter((row) =>
      active.searchKeys.some((key) => String(row[key] ?? '').toLowerCase().includes(needle)),
    );
  }, [rows, search, active.searchKeys]);

  const columns = [
    ...active.columns.map((column) => ({
      title: column.title,
      key: column.key,
      render: (_: unknown, row: Row) => cell(row, column),
    })),
    {
      title: '操作',
      key: 'actions',
      width: 130,
      render: (_: unknown, row: Row) => (
        <Space size={4}>
          <Button size="small" type="link" disabled={row.active === false}
            onClick={() => void disable(active, row)}>
            停用
          </Button>
        </Space>
      ),
    },
  ];

  async function disable(entity: EntityDef, row: Row) {
    if (!token) return;
    const code = String(row.code ?? '');
    if (!code) {
      message.warning('该行没有代码，无法按代码停用');
      return;
    }
    try {
      await callCapability(token, entity.capability, {
        action: 'disable', entity: entity.key, code,
      }, { commandRef: newCommandRef('disable') });
      message.success(`已停用 ${code}`);
      await load(entity);
    } catch (cause) {
      message.error(describeError(cause));
    }
  }

  async function submit(values: Record<string, unknown>) {
    if (!token) return;
    const payload: Record<string, unknown> = { action: 'create' };
    if (['site', 'warehouse', 'zone', 'location', 'location_type', 'owner', 'uom'].includes(active.key)) {
      payload.entity = active.key;
    }
    for (const field of active.fields) {
      const raw = values[field.name];
      if (raw === undefined || raw === null || raw === '') continue;
      if (field.name === 'can_hold' && typeof raw === 'string') {
        payload.can_hold = raw.split(',').map((item) => item.trim()).filter(Boolean);
      } else if (field.kind === 'flag') {
        payload[field.name] = Boolean(raw);
      } else if (field.kind === 'number') {
        payload[field.name] = Number(raw);
      } else if (field.kind === 'select' && field.valueKind === 'code') {
        // The select holds the row id; the capability expects the master-data code.
        const option = (field.options ?? []).find((item) => item.value === raw);
        payload[field.name] = option?.code ?? raw;
      } else {
        payload[field.name] = raw;
      }
    }
    try {
      await callCapability(token, active.capability, payload, { commandRef: newCommandRef('create') });
      message.success('创建成功');
      setCreating(false);
      // Reference data (sites, warehouses, owners, units) just changed: reload it, otherwise
      // the next form would still offer the old list.
      setRefreshKey((value) => value + 1);
      await load(active);
    } catch (cause) {
      message.error(describeError(cause));
    }
  }

  if (!can('masterdata.write')) {
    return (
      <Page title="主数据">
        <Alert type="warning" showIcon message="当前账号没有 masterdata.write 权限，无法维护主数据。" />
      </Page>
    );
  }

  return (
    <Page title="主数据" breadcrumb={['主数据']}
      description="维护仓库结构、业务主体、物料与物流单元。所有写入都通过可信 Capability，服务端重新校验权限与业务约束。"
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
            <Button type="primary" onClick={() => setCreating(true)}>新建{active.title}</Button>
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
            rowKey={(row) => String(row.code ?? row.id ?? JSON.stringify(row))}
            loading={loading}
            dataSource={filtered}
            columns={columns}
            pagination={{ pageSize: 20, showSizeChanger: false, hideOnSinglePage: true }}
            locale={{ emptyText: <EmptyState text={`还没有${active.title}数据`} /> }}
          />
        </div>
      </div>
      <Drawer title={`新建${active.title}`} open={creating} onClose={() => setCreating(false)} width={460}
        destroyOnClose>
        <Form layout="vertical" onFinish={(values) => void submit(values as Record<string, unknown>)}>
          {active.fields.map((field) =>
            field.kind === 'flag' ? (
              <Form.Item key={field.name} name={field.name} label={field.label} valuePropName="checked">
                <Switch />
              </Form.Item>
            ) : (
              <Form.Item key={field.name} name={field.name} label={field.label}
                extra={field.help}
                rules={field.required ? [{ required: true, message: `请填写${field.label}` }] : []}>
                {fieldControl(field)}
              </Form.Item>
            ),
          )}
          <Button type="primary" htmlType="submit" block>创建</Button>
        </Form>
      </Drawer>
    </Page>
  );
}
