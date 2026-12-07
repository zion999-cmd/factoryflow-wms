import { Alert, Button, Form, Input, Modal, Segmented, Select, Space, Table, Tag, Typography, message } from 'antd';
import { useCallback, useEffect, useState } from 'react';
import { useSession } from '../../app/session-context';
import {
  createPrincipal,
  grantRole,
  listPrincipals,
  listSessions,
  revokeSession,
  setPrincipalScopes,
  setPrincipalStatus,
  type PrincipalRow,
} from '../../api/client';
import { describeError } from '../../api/errors';
import { Page } from '../../components/Page';
import { StatusTag } from '../../components/StatusTag';
import { EmptyState } from '../../components/EmptyState';

type Tab = 'principals' | 'sessions';

/** Identity administration: users, roles, scopes and live sessions. */
export function AdminPage() {
  const { token, can, warehouses, owners } = useSession();
  const [tab, setTab] = useState<Tab>('principals');
  const [rows, setRows] = useState<PrincipalRow[]>([]);
  const [sessions, setSessions] = useState<{ session_id: string; principal: string }[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [scopeTarget, setScopeTarget] = useState<PrincipalRow | null>(null);
  const [form] = Form.useForm();
  const [scopeForm] = Form.useForm();

  const load = useCallback(async () => {
    if (!token) return;
    setLoading(true);
    setError(null);
    try {
      if (tab === 'principals') setRows(await listPrincipals(token));
      else setSessions((await listSessions(token)).sessions);
    } catch (cause) {
      setError(describeError(cause));
    } finally {
      setLoading(false);
    }
  }, [token, tab]);

  useEffect(() => {
    void load();
  }, [load]);

  async function create(values: { code: string; kind: string; password?: string; display_name?: string }) {
    if (!token) return;
    try {
      await createPrincipal(token, values);
      message.success('已创建主体');
      setCreating(false);
      form.resetFields();
      await load();
    } catch (cause) {
      message.error(describeError(cause));
    }
  }

  async function toggleStatus(row: PrincipalRow) {
    if (!token) return;
    const next = row.status === 'active' ? 'disabled' : 'active';
    try {
      await setPrincipalStatus(token, row.code, next);
      await load();
    } catch (cause) {
      message.error(describeError(cause));
    }
  }

  async function applyScopes(values: { warehouse_ids: number[]; owner_ids: number[] }) {
    if (!token || !scopeTarget) return;
    try {
      await setPrincipalScopes(token, scopeTarget.code, values.warehouse_ids ?? [],
        values.owner_ids ?? []);
      message.success('作用域已更新（下次登录生效）');
      setScopeTarget(null);
      await load();
    } catch (cause) {
      message.error(describeError(cause));
    }
  }

  async function assignRole(row: PrincipalRow) {
    if (!token) return;
    const role = window.prompt('角色代码（例如 admin / operator）');
    if (!role) return;
    try {
      await grantRole(token, row.code, role);
      message.success('角色已授予');
      await load();
    } catch (cause) {
      message.error(describeError(cause));
    }
  }

  if (!can('admin.identity')) {
    return (
      <Page title="系统管理">
        <Alert type="warning" showIcon message="当前账号缺少 admin.identity 权限，无法进入系统管理。" />
      </Page>
    );
  }

  return (
    <Page title="系统管理" breadcrumb={['系统管理']}
      description="用户、角色、授权仓库/货主与在线会话。所有变更都由服务端审计。"
      extra={<Button onClick={() => void load()}>刷新</Button>}>
      <div className="ffwms-toolbar">
        <Segmented<Tab>
          value={tab}
          onChange={(value) => setTab(value)}
          options={[{ label: '主体与权限', value: 'principals' }, { label: '在线会话', value: 'sessions' }]}
        />
        {tab === 'principals' && (
          <Button type="primary" onClick={() => setCreating(true)}>新建主体</Button>
        )}
      </div>
      {error && <Alert type="error" showIcon message={error} style={{ marginBottom: 12 }} />}
      {tab === 'principals' ? (
        <Table size="small" rowKey="code" loading={loading} dataSource={rows}
          pagination={{ pageSize: 20, hideOnSinglePage: true }}
          locale={{ emptyText: <EmptyState text="还没有主体" /> }}
          columns={[
            { title: '账号', dataIndex: 'code' },
            { title: '类型', dataIndex: 'kind' },
            { title: '名称', dataIndex: 'display_name' },
            { title: '状态', render: (_, row) => <StatusTag state={row.status} /> },
            {
              title: '作用域',
              render: (_, row) => (
                <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                  仓库 {row.warehouse_ids?.length ?? 0} / 货主 {row.owner_ids?.length ?? 0}
                </Typography.Text>
              ),
            },
            {
              title: '操作',
              render: (_, row) => (
                <Space size={4}>
                  <Button size="small" type="link" onClick={() => setScopeTarget(row)}>授权</Button>
                  <Button size="small" type="link" onClick={() => void assignRole(row)}>角色</Button>
                  <Button size="small" type="link" onClick={() => void toggleStatus(row)}>
                    {row.status === 'active' ? '停用' : '启用'}
                  </Button>
                </Space>
              ),
            },
          ]}
        />
      ) : (
        <Table size="small" rowKey="session_id" loading={loading} dataSource={sessions}
          pagination={{ pageSize: 20, hideOnSinglePage: true }}
          locale={{ emptyText: <EmptyState text="没有在线会话" /> }}
          columns={[
            { title: '会话', dataIndex: 'session_id', render: (value: string) => value.slice(0, 8) },
            { title: '主体', dataIndex: 'principal' },
            {
              title: '操作',
              render: (_, row) => (
                <Button size="small" danger onClick={async () => {
                  if (!token) return;
                  try {
                    await revokeSession(token, row.session_id);
                    await load();
                  } catch (cause) {
                    message.error(describeError(cause));
                  }
                }}>
                  强制下线
                </Button>
              ),
            },
          ]}
        />
      )}

      <Modal title="新建主体" open={creating} onCancel={() => setCreating(false)} footer={null}
        destroyOnClose>
        <Form form={form} layout="vertical" onFinish={(values) => void create(values as {
          code: string; kind: string; password?: string; display_name?: string;
        })}>
          <Form.Item name="code" label="账号" rules={[{ required: true }]}>
            <Input autoComplete="off" />
          </Form.Item>
          <Form.Item name="kind" label="类型" initialValue="user" rules={[{ required: true }]}>
            <Select options={[
              { value: 'user', label: '用户' },
              { value: 'service', label: '服务' },
              { value: 'device', label: '设备' },
              { value: 'agent', label: 'Agent' },
            ]} />
          </Form.Item>
          <Form.Item name="display_name" label="显示名称">
            <Input />
          </Form.Item>
          <Form.Item name="password" label="初始密码（用户必填）"
            extra="密码只经此提交给服务端做哈希，页面不留存。">
            <Input.Password autoComplete="new-password" />
          </Form.Item>
          <Button type="primary" htmlType="submit" block>创建</Button>
        </Form>
      </Modal>

      <Modal title={`授权作用域 · ${scopeTarget?.code ?? ''}`} open={scopeTarget !== null}
        onCancel={() => setScopeTarget(null)} footer={null} destroyOnClose>
        <Form form={scopeForm} layout="vertical" onFinish={(values) => void applyScopes(values as {
          warehouse_ids: number[]; owner_ids: number[];
        })}>
          <Form.Item name="warehouse_ids" label="授权仓库"
            initialValue={scopeTarget?.warehouse_ids ?? []}>
            <Select mode="multiple" options={warehouses.map((row) => ({
              value: row.id, label: `${row.code} · ${row.name}`,
            }))} />
          </Form.Item>
          <Form.Item name="owner_ids" label="授权货主"
            initialValue={scopeTarget?.owner_ids ?? []}>
            <Select mode="multiple" options={owners.map((row) => ({
              value: row.id, label: `${row.code} · ${row.name}`,
            }))} />
          </Form.Item>
          <Tag color="orange">作用域是不可扩大的边界：服务端仍按最终授权判定。</Tag>
          <Button type="primary" htmlType="submit" block style={{ marginTop: 12 }}>保存</Button>
        </Form>
      </Modal>
    </Page>
  );
}
