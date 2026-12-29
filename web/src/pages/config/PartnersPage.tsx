/**
 * Business partners (P0007): suppliers, customers and carriers as parties.
 *
 * A partner is not an owner: ownership decides who may hold stock, a partner records who delivers,
 * receives or carries it. The screen keeps that visible — the owner links are shown explicitly,
 * and the last link cannot be removed (the server refuses it; the screen explains why).
 */
import { Alert, Button, Card, Input, Modal, Select, Space, Table, Tag, Typography, message }
  from 'antd';
import { useEffect, useState } from 'react';
import { DefinitionPicker } from '../../components/console/BusinessReason';
import { PartnerOrders } from './PartnerOrders';
import type { PartnerCategory } from '../../api/config';
import { Page } from '../../components/Page';
import { ObjectPicker } from '../../components/console/ObjectPicker';
import { useSession } from '../../app/session-context';
import { useSubmission } from '../../api/submission';
import { describeError } from '../../api/errors';
import { loadPartners, type PartnerRow } from '../../api/config';

const ROLES = [
  { value: 'SUPPLIER', label: '供应商' },
  { value: 'CUSTOMER', label: '客户' },
  { value: 'CARRIER', label: '承运商' },
];

const ROLE_LABEL: Record<string, string> = {
  SUPPLIER: '供应商', CUSTOMER: '客户', CARRIER: '承运商',
};

export function PartnersPage() {
  const { token, session, owners, scope } = useSession();
  const submit = useSubmission();
  const canWrite = (session?.permissions ?? []).includes('masterdata.write');
  const [rows, setRows] = useState<PartnerRow[]>([]);
  const [page, setPage] = useState(1);
  const [revision, setRevision] = useState(0);
  const [total, setTotal] = useState(0);
  const [search, setSearch] = useState('');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [open, setOpen] = useState(false);
  const [editing, setEditing] = useState<PartnerRow | null>(null);
  const [usage,setUsage] = useState<PartnerRow>();
  const [category,setCategory] = useState<PartnerCategory|null>();
  const ownerLabel = (id: number) => {
    const row = owners.find((owner) => owner.id === id);
    return row ? `${row.code} · ${row.name}` : `#${id}`;
  };

  const [form, setForm] = useState<{ code: string; name: string; roles: string[];
    ownerIds: number[] }>({ code: '', name: '', roles: ['SUPPLIER'], ownerIds: [] });

  useEffect(() => {
    setPage(1);
    setUsage(undefined);
    setOpen(false);
    setEditing(null);
  }, [scope.ownerId, scope.warehouseId, token]);

  useEffect(() => {
    if (!token) return;
    let current = true;
    setLoading(true);
    setRows([]);
    void loadPartners(token, { search, ownerId: scope.ownerId,
      offset: (page - 1) * 25, limit: 25 })
      .then(({ result }) => {
        if (!current) return;
        setRows(result.rows);
        setTotal(result.total);
        setPage(Math.min(page, Math.max(1, Math.ceil(result.total / 25))));
        setError(null);
      })
      .catch((cause) => { if (current) setError(describeError(cause)); })
      .finally(() => { if (current) setLoading(false); });
    return () => { current = false; };
  }, [token, search, scope.ownerId, page, revision]);

  const write = async (payload: Record<string, unknown>, label: string) => {
    const outcome = await submit.write('CAP-CFG-007', payload);
    if (outcome.kind === 'duplicate') {
      message.info('正在提交，请等待原操作结果。');
      return;
    }
    if (outcome.kind === 'done') {
      message.success(`${label}：已完成`);
      setOpen(false);
      setEditing(null);
      setRevision((n) => n + 1);
      return;
    }
    if (outcome.kind === 'refused') message.error(describeError(outcome.error));
  };

  return (
    <Page title="业务伙伴" breadcrumb={['基础配置', '业务伙伴']}
      description="供应商、客户与承运商。伙伴用于标识业务对手，不是货主，不授予库存权属；伙伴必须关联到具体货主后才能由该货主的业务使用。">
      {error && <Alert type="warning" showIcon message={error} style={{ marginBottom: 12 }} />}
      <Card size="small">
        <Space wrap style={{ marginBottom: 12 }}>
          <Input.Search allowClear placeholder="搜索代码或名称" style={{ width: 240 }}
            value={search} onChange={(event) => { setPage(1); setSearch(event.target.value); }} />
          {canWrite && (
            <Button type="primary" onClick={() => {
              setEditing(null);
              setCategory(undefined);
              // One owner in scope means there is no choice to make; several means the
              // operator must say which owner this partner belongs to.
              setForm({ code: '', name: '', roles: ['SUPPLIER'],
                ownerIds: scope.ownerId
                  ? [scope.ownerId] : (owners.length === 1 ? [owners[0]!.id] : []) });
              setOpen(true);
            }}>新建伙伴</Button>
          )}
          <Typography.Text type="secondary">共 {total} 个</Typography.Text>
        </Space>
        <Table size="small" rowKey="id" loading={loading} dataSource={rows} pagination={{ current: page, pageSize: 25, total,
            showSizeChanger: false, onChange: setPage }}
          columns={[
            { title: '代码', dataIndex: 'code', width: 160 },
            { title: '名称', dataIndex: 'name', width: 220 },
            { title: '角色', dataIndex: 'roles', width: 200,
              render: (value: string[]) => <Space size={4}>
                {value.map((role) => <Tag key={role}>{ROLE_LABEL[role] ?? role}</Tag>)}
              </Space> },
            { title: '伙伴分类', render: (_,row) => row.classification
              ? row.classification.name+' · 第'+row.classification.version+'版' : '—' },
            { title: '关联货主', dataIndex: 'owners',
              render: (value: PartnerRow['owners']) => value.length
                ? value.map((owner) => owner.code ?? `#${owner.id}`).join('、')
                : '—' },
            { title: '状态', dataIndex: 'active', width: 90,
              render: (value: boolean) => <Tag color={value ? 'green' : 'default'}>
                {value ? '启用' : '停用'}</Tag> },
            { title: '业务引用', render: (_,row) => <Button size="small" type="link"
              onClick={()=>setUsage(row)}>关联原单</Button> },
            ...(canWrite ? [{
              title: '操作', width: 240,
              render: (_: unknown, row: PartnerRow) => (
                <Space wrap>
                  <Button size="small" onClick={() => {
                    setEditing(row);
                    setCategory(undefined);
                    setForm({ code: row.code, name: row.name, roles: row.roles,
                      ownerIds: row.owner_ids });
                    setOpen(true);
                  }}>编辑</Button>
                  <Button size="small" danger={row.active} onClick={() => void write({
                    action: row.active ? 'disable' : 'enable', id: row.id,
                    expected_version: row.version,
                  }, row.active ? '停用伙伴' : '启用伙伴')}>
                    {row.active ? '停用' : '启用'}
                  </Button>
                </Space>
              ),
            }] : []),
          ]} />
      </Card>

      {usage && <PartnerOrders partner={usage} close={()=>setUsage(undefined)}/>}
      <Modal open={open} destroyOnClose title={editing ? `编辑 ${editing.code}` : '新建伙伴'}
        onCancel={() => { setOpen(false); setEditing(null); }}
        okText="提交" cancelText="取消"
        onOk={() => {
          const changes=category===undefined ? {} : {classification:category
            ? {code:category.code,version:category.version}:null};
          if (editing) {
            void write({ ...changes, action: 'update', id: editing.id, name: form.name,
              roles: form.roles, expected_version: editing.version }, '保存伙伴');
          } else {
            void write({ ...changes, action: 'create', code: form.code, name: form.name,
              roles: form.roles, linked_owner_ids: form.ownerIds }, '新建伙伴');
          }
        }}>
        <Space direction="vertical" style={{ width: '100%' }}>
          <Input addonBefore="代码" placeholder="伙伴代码" value={form.code}
            disabled={Boolean(editing)}
            onChange={(event) => setForm({ ...form, code: event.target.value })} />
          <Input addonBefore="名称" placeholder="伙伴名称" value={form.name}
            onChange={(event) => setForm({ ...form, name: event.target.value })} />
          <div>
            <Typography.Text type="secondary">角色</Typography.Text>
            <Select mode="multiple" style={{ width: '100%' }} value={form.roles}
              options={ROLES}
              onChange={(value) => setForm({ ...form, roles: value })} />
          </div>
          <DefinitionPicker group="partner.category" title="伙伴分类"
            value={category ? {...category,group:'partner.category'}
              : category===undefined && editing?.classification
                ? {...editing.classification,group:'partner.category'} : undefined}
            onChange={v=>setCategory(v??null)}/>
          {!editing && (
            <div>
              <Typography.Text type="secondary">
                关联货主（至少一个；只能选择你有权访问的货主）
              </Typography.Text>
              <Space wrap style={{ marginTop: 4 }}>
                {form.ownerIds.map((id) => (
                  <Tag key={id} closable onClose={() => setForm({
                    ...form, ownerIds: form.ownerIds.filter((value) => value !== id),
                  })}>
                    {ownerLabel(id)}
                  </Tag>
                ))}
              </Space>
              {/* The list comes from the server, already filtered to the caller's scope: a
                  client-side filter over everything would be a display habit, not a boundary. */}
              <ObjectPicker kind="owner" placeholder="搜索并添加货主"
                value={null}
                onChange={(value) => {
                  if (!value) return;
                  setForm({
                    ...form,
                    ownerIds: form.ownerIds.includes(value)
                      ? form.ownerIds : [...form.ownerIds, value],
                  });
                }} />
            </div>
          )}
          {editing && (
            <Typography.Paragraph type="secondary" style={{ fontSize: 12 }}>
              当前关联货主：{editing.owners.map((owner) => owner.code).join('、') || '—'}。
              最后一个关联不可移除：如需停止使用请停用伙伴。
            </Typography.Paragraph>
          )}
        </Space>
      </Modal>
    </Page>
  );
}
