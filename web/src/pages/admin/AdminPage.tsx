import { RoleDesk, GrantExplanation } from './RoleDesk';
import {
  Alert, Button, Card, Descriptions, Drawer, Form, Input, Modal, Segmented, Select, Space,
  Table, Tag, Typography, message,
} from 'antd';
import { useCallback, useEffect, useState } from 'react';
import { useSession } from '../../app/session-context';
import {
  createDelegation,
  createPrincipal,
  createServicePrincipal,
  getPrincipal,
  grantRole,
  listDelegations,
  listPrincipals,
  listRoles,
  listSessions,
  revokeDelegation,
  revokeRole,
  revokeSession,
  rotateCredential,
  setPrincipalScopes,
  setPrincipalStatus,
  roleImpact,
  setRoleState,
  type DelegationRow,
  type PrincipalDetail,
  type PrincipalRow,
  type RoleImpact,
  type RoleRow,
} from '../../api/client';
import { describeError } from '../../api/errors';
import { Page } from '../../components/Page';
import { StatusTag } from '../../components/StatusTag';
import { EmptyState } from '../../components/EmptyState';
import { useSubmission } from '../../api/submission';

import { AccessReviews } from './AccessReviews';
import { request } from '../../api/http';

import { ModelSettings } from './ModelSettings';
import { Knowledge } from './Knowledge';
type Tab = 'knowledge' | 'models' | 'reviews' | 'principals' | 'roles' | 'sessions' | 'delegations';

/**
 * Platform administration: principals, roles, scopes, credentials, sessions and delegations.
 *
 * A secret (service/device credential) is shown exactly once, in a dialog the operator must
 * close, and is never written to browser storage: the backend hashes it and cannot show it
 * again, so persisting a copy here would only create a leak.
 */
export function AdminPage() {
  const { token, can, warehouses, owners, session } = useSession();
  const [tab, setTab] = useState<Tab>(can('admin.identity') ? 'principals' : 'reviews');
  const [reset, setReset] = useState('');
  const [staffFilter,setStaffFilter]=useState('');
  const [principals, setPrincipals] = useState<PrincipalRow[]>([]);
  const [roles, setRoles] = useState<RoleRow[]>([]);
  const [sessions, setSessions] = useState<{ session_id: string; principal: string }[]>([]);
  const [delegations, setDelegations] = useState<DelegationRow[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [detail, setDetail] = useState<PrincipalDetail | null>(null);
  const [scopeTarget, setScopeTarget] = useState<PrincipalRow | null>(null);
  const [roleImpactRow, setRoleImpact] = useState<RoleImpact | null>(null);
  const [roleBusy, setRoleBusy] = useState(false);
  const [secret, setSecret] = useState<{ code: string; secret: string } | null>(null);
  const [creating, setCreating] = useState<'new' | 'service' | null>(null);
  const [form] = Form.useForm();
  const [serviceForm] = Form.useForm();
  const [scopeForm] = Form.useForm();
  const [delegationForm] = Form.useForm();
  const submit = useSubmission();

  const load = useCallback(async () => {
    if (!token) return;
    setLoading(true);
    setError(null);
    try {
      if (tab === 'principals') {
        setPrincipals(await listPrincipals(token));
        setRoles(await listRoles(token));
      }
      if (tab === 'roles') {
        setRoles(await listRoles(token));
      }
      if (tab === 'sessions') setSessions((await listSessions(token)).sessions);
      if (tab === 'delegations') setDelegations(await listDelegations(token));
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
      setCreating(null);
      form.resetFields();
      await load();
    } catch (cause) {
      message.error(describeError(cause));
    }
  }

  async function createService(values: { code: string; kind: string; display_name?: string }) {
    if (!token) return;
    try {
      const created = await createServicePrincipal(token, values);
      setSecret({ code: created.code, secret: created.secret });
      setCreating(null);
      serviceForm.resetFields();
      await load();
    } catch (cause) {
      message.error(describeError(cause));
    }
  }

  async function rotate(code: string) {
    if (!token) return;
    try {
      const rotated = await rotateCredential(token, code);
      setSecret({ code, secret: rotated.secret });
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
      message.success('作用域已更新，下次请求按新范围校验。重新登录可刷新范围选项。');
      setScopeTarget(null);
      await load();
    } catch (cause) {
      message.error(describeError(cause));
    }
  }

  async function toggleRole(row: RoleRow) {
    if (!token) return;
    if (row.active) {
      // Disabling a role takes rights away from people. Show what it would do — how many
      // accounts hold it, whether it carries platform administration — and wait for a
      // deliberate confirmation instead of removing it on one click.
      try {
        const impact = await roleImpact(token, row.code);
        setRoleImpact(impact);
      } catch (cause) {
        message.error(describeError(cause));
      }
      return;
    }
    try {
      await setRoleState(token, row.code, true, row.version);
      message.success('角色已启用');
      await load();
    } catch (cause) {
      message.error(describeError(cause));
    }
  }

  async function confirmDisableRole() {
    if (!token || !roleImpactRow) return;
    setRoleBusy(true);
    try {
      await setRoleState(token, roleImpactRow.code, false, roleImpactRow.version);
      message.success('角色已停用');
      setRoleImpact(null);
      await load();
    } catch (cause) {
      message.error(describeError(cause));
    } finally {
      setRoleBusy(false);
    }
  }

  async function assignRole(row: PrincipalRow, role: string) {
    if (!token || !role) return;
    try {
      await grantRole(token, row.code, role);
      message.success('角色已授予');
      await load();
    } catch (cause) {
      message.error(describeError(cause));
    }
  }

  async function removeRole(principalCode: string, roleCode: string) {
    if (!token) return;
    try {
      await revokeRole(token, principalCode, roleCode);
      message.success('角色已撤销');
      setDetail(await getPrincipal(token, principalCode));
      await load();
    } catch (cause) {
      message.error(describeError(cause));
    }
  }

  async function addDelegation(values: {
    agent_code: string; delegator_code: string; purpose?: string;
  }) {
    if (!token) return;
    try {
      await createDelegation(token, values);
      message.success('委托已建立');
      delegationForm.resetFields();
      await load();
    } catch (cause) {
      message.error(describeError(cause));
    }
  }

  if (!can('admin.identity') && can('admin.authorize')) {
    return <Page title="独立授权复核"><AccessReviews /></Page>;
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
      description="主体、角色、授权、凭证、会话与委托。所有变更均写入审计记录；凭证只显示一次。"
      extra={<Button onClick={() => void load()}>刷新</Button>}>
      <div className="ffwms-toolbar">
        <Segmented<Tab>
          value={tab}
          onChange={(value) => setTab(value)}
          options={[
            { label: '主体与权限', value: 'principals' },
            { label: '角色', value: 'roles' },
            { label: '授权复核', value: 'reviews' },
            { label: '在线会话', value: 'sessions' },
            { label: '委托', value: 'delegations' },
            ...(can('admin.knowledge') && session?.global_scope ? [{label:'产品知识',value:'knowledge' as const}] : []),
            ...(can('admin.model') && session?.global_scope ? [{ label:'助手模型', value:'models' as const }] : []),
          ]}
        />
        {tab === 'principals' && (
          <Space>
            <Input allowClear placeholder="查找账号、姓名或岗位" value={staffFilter} onChange={e=>setStaffFilter(e.target.value)}/>
            <Button type="primary" onClick={() => setCreating('new')}>新建主体</Button>
            <Button onClick={() => setCreating('service')}>签发服务/设备凭证</Button>
          </Space>
        )}
      </div>
      {error && <Alert type="error" showIcon message={error} style={{ marginBottom: 12 }} />}

      {tab === 'principals' && (
        <Table size="small" rowKey="code" loading={loading} dataSource={principals.filter(row=>
            [row.code,row.display_name,...(row.roles??[])].join(' ').toLowerCase().includes(staffFilter.trim().toLowerCase()))}
          pagination={{ pageSize: 20, hideOnSinglePage: true }}
          locale={{ emptyText: <EmptyState text="还没有主体" /> }}
          columns={[
            { title: '账号', dataIndex: 'code' },
            { title: '类型', dataIndex: 'kind' },
            { title: '状态', render: (_, row) => <StatusTag state={row.status} /> },
            { title: '角色', render: (_, row) => (row.roles ?? []).map((r) => <Tag key={r}>{r}</Tag>) },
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
                <Space size={2} wrap>
                  <Button size="small" type="link" onClick={async () => {
                    if (!token) return;
                    try {
                      setDetail(await getPrincipal(token, row.code));
                    } catch (cause) {
                      message.error(describeError(cause));
                    }
                  }}>详情</Button>
                  <Button size="small" type="link" onClick={() => setScopeTarget(row)}>授权</Button>
                  {row.kind === 'user' && <Button size="small" type="link" onClick={()=>setReset(row.code)}>重置密码</Button>}
                  <Select size="small" style={{ minWidth: 170 }} placeholder="授予角色"
                    value={undefined} showSearch optionFilterProp="label"
                    options={roles.filter((role) => role.active).map((role) => ({
                      value: role.code, label: `${role.name || role.code}`,
                    }))}
                    onChange={(value: string) => void assignRole(row, value)} />
                  {row.kind === 'service' || row.kind === 'device' ? (
                    <Button size="small" type="link" onClick={() => void rotate(row.code)}>轮换凭证</Button>
                  ) : null}
                  <Button size="small" type="link" onClick={() => void toggleStatus(row)}>
                    {row.status === 'active' ? '停用' : '启用'}
                  </Button>
                </Space>
              ),
            },
          ]}
        />
      )}

      {tab === 'reviews' && <AccessReviews />}
      {tab === 'roles' && <RoleDesk roles={roles} loading={loading} reload={load} toggle={toggleRole} />}

      <Modal open={Boolean(roleImpactRow)} title={`停用角色 ${roleImpactRow?.code ?? ''}`}
        okText="确认停用" cancelText="取消" okButtonProps={{ danger: true, loading: roleBusy, disabled: roleImpactRow?.blocked }}
        onCancel={() => setRoleImpact(null)} onOk={() => void confirmDisableRole()}>
        {roleImpactRow && (
          <Space direction="vertical" style={{ width: '100%' }}>
            <Typography.Paragraph style={{ marginBottom: 0 }}>
              该角色由 {roleImpactRow.principal_count} 个账号持有
              （其中 {roleImpactRow.active_principal_count} 个在用），
              授予 {roleImpactRow.permissions.length} 项权限。
              停用后下次请求按剩余启用角色重新授权，其他角色授予的相同权限仍可能有效。
            </Typography.Paragraph>
            {roleImpactRow.principals.length > 0 && (
              <Typography.Paragraph type="secondary" style={{ marginBottom: 0, fontSize: 12 }}>
                持有账号：{roleImpactRow.principals.map((row) => row.code).join('、')}
              </Typography.Paragraph>
            )}
            {roleImpactRow.blocked && (
              <Alert type="error" showIcon message={roleImpactRow.reason ?? '不能停用'}
                description="平台必须始终保留一个可用的管理员，请先为其他账号授予管理员角色。" />
            )}
          </Space>
        )}
      </Modal>

      {tab==='knowledge' && can('admin.knowledge') && session?.global_scope && <Knowledge/>}
      {tab==='models' && can('admin.model') && session?.global_scope && <ModelSettings/>}
      {tab === 'sessions' && (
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
                }}>强制下线</Button>
              ),
            },
          ]}
        />
      )}

      {tab === 'delegations' && (
        <Space direction="vertical" size={16} style={{ width: '100%' }}>
          <Card variant="outlined" title="新建委托（Agent 代表用户）">
            <Form form={delegationForm} layout="inline"
              onFinish={(values) => void addDelegation(values as {
                agent_code: string; delegator_code: string; purpose?: string;
              })}>
              <Form.Item name="agent_code" rules={[{ required: true }]}>
                <Input placeholder="Agent 账号" style={{ width: 180 }} />
              </Form.Item>
              <Form.Item name="delegator_code" rules={[{ required: true }]}>
                <Input placeholder="委托人账号" style={{ width: 180 }} />
              </Form.Item>
              <Form.Item name="purpose">
                <Input placeholder="用途" style={{ width: 220 }} />
              </Form.Item>
              <Button type="primary" htmlType="submit">建立委托</Button>
            </Form>
          </Card>
          <Table size="small" rowKey={(row) => `${row.agent_code}-${row.delegator_code}`}
            loading={loading} dataSource={delegations} pagination={false}
            locale={{ emptyText: <EmptyState text="还没有委托" /> }}
            columns={[
              { title: 'Agent', dataIndex: 'agent_code' },
              { title: '委托人', dataIndex: 'delegator_code' },
              { title: '用途', dataIndex: 'purpose' },
              { title: '状态', render: (_, row) => <StatusTag state={row.status} /> },
              {
                title: '操作',
                render: (_, row) => (
                  <Button size="small" danger onClick={async () => {
                    if (!token) return;
                    try {
                      await revokeDelegation(token, row.agent_code, row.delegator_code);
                      await load();
                    } catch (cause) {
                      message.error(describeError(cause));
                    }
                  }}>撤销</Button>
                ),
              },
            ]}
          />
        </Space>
      )}

      <Modal title="新建主体" open={creating === 'new'} onCancel={() => setCreating(null)}
        footer={null} destroyOnClose>
        <Form form={form} layout="vertical" onFinish={(values) => void create(values as {
          code: string; kind: string; password?: string; display_name?: string;
        })}>
          <Form.Item name="code" label="账号" rules={[{ required: true }]}>
            <Input autoComplete="off" />
          </Form.Item>
          <Form.Item name="kind" label="类型" initialValue="user">
            <Select options={[
              { value: 'user', label: '用户' },
              { value: 'agent', label: 'Agent（需委托）' },
            ]} />
          </Form.Item>
          <Form.Item name="display_name" label="显示名称"><Input /></Form.Item>
          <Form.Item name="password" label="初始密码（用户必填）"
            extra="密码仅以不可逆摘要保存，页面不留存。">
            <Input.Password autoComplete="new-password" />
          </Form.Item>
          <Button type="primary" htmlType="submit" block loading={submit.busy}>创建</Button>
        </Form>
      </Modal>

      <Modal title="签发服务/设备凭证" open={creating === 'service'}
        onCancel={() => setCreating(null)} footer={null} destroyOnClose>
        <Form form={serviceForm} layout="vertical" onFinish={(values) => void createService(values as {
          code: string; kind: string; display_name?: string;
        })}>
          <Form.Item name="code" label="账号" rules={[{ required: true }]}>
            <Input autoComplete="off" />
          </Form.Item>
          <Form.Item name="kind" label="类型" initialValue="service">
            <Select options={[
              { value: 'service', label: '服务' },
              { value: 'device', label: '设备' },
            ]} />
          </Form.Item>
          <Form.Item name="display_name" label="显示名称"><Input /></Form.Item>
          <Alert type="info" showIcon style={{ marginBottom: 12 }}
            message="凭证只显示一次；系统仅保存不可逆摘要。" />
          <Button type="primary" htmlType="submit" block>签发</Button>
        </Form>
      </Modal>

      <Modal title={`新凭证 · ${secret?.code ?? ''}`} open={secret !== null}
        onCancel={() => setSecret(null)}
        footer={<Button type="primary" onClick={() => setSecret(null)}>我已保存</Button>}>
        <Alert type="warning" showIcon message="关闭后将无法再次查看；请立即安全保存。" />
        <Typography.Paragraph copyable={{ text: secret?.secret ?? '' }} style={{ marginTop: 12 }}>
          <code>{secret?.secret}</code>
        </Typography.Paragraph>
      </Modal>

      <Modal title={`重置密码 · ${reset}`} open={!!reset} onCancel={()=>setReset('')} footer={null} destroyOnClose>
        <Alert type="warning" message="提交成功后原登录及委托失效。敏感岗位须经独立复核，系统不保存申请时输入的密码。" />
        <Form layout="vertical" preserve={false} onFinish={async values=>{
          try {
            await request('/v1/admin/principals/' + encodeURIComponent(reset) + '/password',
              {method:'POST',token, body:{password:values.password}});
            message.success('已重置密码并终止原会话');
          } catch (e) { message.error(describeError(e)); }
          finally { setReset(''); }
        }}>
          <Form.Item name="password" label="新密码" rules={[{required:true,min:8,max:256}]}>
            <Input.Password autoComplete="new-password" />
          </Form.Item>
          <Button htmlType="submit">提交重置</Button>
        </Form>
      </Modal>

      <Modal title={`授权作用域 · ${scopeTarget?.code ?? ''}`} open={scopeTarget !== null}
        onCancel={() => setScopeTarget(null)} footer={null} destroyOnClose>
        <Form form={scopeForm} preserve={false} layout="vertical" onFinish={(values) => void applyScopes(values as {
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
          <Tag color="orange">授权范围不可扩大：以已授予的授权为最终依据。</Tag>
          <Button type="primary" htmlType="submit" block style={{ marginTop: 12 }}>保存</Button>
        </Form>
      </Modal>

      <Drawer title={`主体详情 · ${detail?.code ?? ''}`} open={detail !== null}
        onClose={() => setDetail(null)} width={480} destroyOnClose>
        {detail && (
          <Space direction="vertical" size={12} style={{ width: '100%' }}>
            <Descriptions size="small" column={1} bordered>
              <Descriptions.Item label="账号">{detail.code}</Descriptions.Item>
              <Descriptions.Item label="类型">{detail.kind}</Descriptions.Item>
              <Descriptions.Item label="状态"><StatusTag state={detail.status} /></Descriptions.Item>
              <Descriptions.Item label="角色">
                {(detail.roles ?? []).map((role) => (
                  <Tag key={role} closable onClose={e=>{e.preventDefault();void removeRole(detail.code, role);}}>
                    {role}
                  </Tag>
                ))}
              </Descriptions.Item>
              <Descriptions.Item label="锁定至">
                {detail.locked_until ?? '未锁定'}
              </Descriptions.Item>
            </Descriptions>
            <GrantExplanation key={detail.code} detail={detail}/>
          </Space>
        )}
      </Drawer>
    </Page>
  );
}
