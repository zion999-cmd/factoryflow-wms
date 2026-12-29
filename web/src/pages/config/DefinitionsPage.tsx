/**
 * Standard definitions (P0007): the vocabulary the whole product offers.
 *
 * The screen states the distinction that the data makes: fixed vocabulary is published by the
 * application and cannot be edited (its codes switch validation and capacity rules); customer
 * categories can be maintained, with a stable code and an explicit version. Nothing here lets a
 * user invent behaviour — only labels.
 */
import { Alert, Button, Card, Input, Modal, Select, Space, Switch, Table, Tabs, Tag,
  Typography, message } from 'antd';
import { type ComponentRef, useEffect, useMemo, useRef, useState } from 'react';
import { saveBlob } from '../../api/workbook';
import { invokeRead } from '../../api/commands';
import { MasterImport } from './MasterImport';
import { Page } from '../../components/Page';
import { useSession } from '../../app/session-context';
import { useSubmission } from '../../api/submission';
import { describeError } from '../../api/errors';
import {
  loadDefinitionGroups, loadDefinitionItems,
  type DefinitionGroupRow, type DefinitionItemRow,
} from '../../api/config';

import { DefinitionHistory } from './DefinitionHistory';

import { OperationForm } from '../../components/console/OperationForm';
import type { ReasonRequirement } from '../../api/config';

export function DefinitionsPage() {
  const [policy,setPolicy]=useState<ReasonRequirement>();
  const { token, session, scopeGeneration } = useSession();
  const [selected,setSelected]=useState<DefinitionItemRow>();
  const submit = useSubmission();
  const canWrite = session?.global_scope && session.permissions.includes('config.manage');
  const [groups, setGroups] = useState<DefinitionGroupRow[]>([]);
  const [group, setGroup] = useState<string>('zone.kind');
  const [rows, setRows] = useState<DefinitionItemRow[]>([]);
  const [page, setPage] = useState(1);
  const [revision, setRevision] = useState(0);
  const [total, setTotal] = useState(0);
  const [search, setSearch] = useState('');
  const [activeOnly, setActiveOnly] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [editing, setEditing] = useState<DefinitionItemRow | null>(null);
  const closeImport=useRef<ComponentRef<typeof Button>>(null);
  const [importing,setImporting]=useState(false);
  const [exporting,setExporting]=useState(false);
  const [creating, setCreating] = useState(false);
  const [form, setForm] = useState({ code: '', name: '', description: '' });

  useEffect(() => {
    if (!token) return;
    void loadDefinitionGroups(token)
      .then((result) => setGroups(result.result.groups))
      .catch((cause) => setError(describeError(cause)));
  }, [token]);

  useEffect(() => {
    if (!token) return;
    let current = true;
    setLoading(true);
    setRows([]);
    void loadDefinitionItems(token, group, { search, active: activeOnly ? true : undefined,
      offset: (page - 1) * 25, limit: 25 })
      .then(({ result }) => {
        if (!current) return;
        setRows(result.rows);
        setPolicy(result.requirement);
        setTotal(result.total);
        setPage(Math.min(page, Math.max(1, Math.ceil(result.total / 25))));
        setError(null);
      })
      .catch((cause) => { if (current) setError(describeError(cause)); })
      .finally(() => { if (current) setLoading(false); });
    return () => { current = false; };
  }, [token, group, search, activeOnly, page, revision]);

  const current = useMemo(() => groups.find((row) => row.code === group),
    [groups, group]);

  const reload = () => {
    if (!token) return;
    setRevision((n) => n + 1);
    void loadDefinitionGroups(token)
      .then((result) => setGroups(result.result.groups))
      .catch(() => undefined);
  };

  const download = async () => {
    if (!current) return;
    setExporting(true);
    try {
      const {result}=await invokeRead<{workbook:string;total:number}>(token,'CAP-CFG-001',{
        action:'list_items', group, search:search||undefined, active:activeOnly||undefined, download:true,
      });
      saveBlob(result.workbook,current.name+'-定义清单.xlsx');
      message.success('已导出'+current.name+' '+result.total+' 项');
    } catch (cause) {
      message.error(describeError(cause));
    } finally {
      setExporting(false);
    }
  };

  const write = async (payload: Record<string, unknown>, label: string) => {
    const outcome = await submit.write('CAP-CFG-002', payload);
    if (outcome.kind === 'duplicate') {
      message.info('正在提交，请等待原操作结果。');
      return;
    }
    if (outcome.kind === 'done') {
      message.success(`${label}：已完成`);
      setEditing(null);
      setCreating(false);
      setForm({ code: '', name: '', description: '' });
      reload();
      return;
    }
    if (outcome.kind === 'unknown') {
      setError('定义变更结果待核实。请先查看命令回执和当前版本。');
      return;
    }
    if (outcome.kind === 'refused') {
      message.error(describeError(outcome.error));
    }
  };

  const columns = [
    { title: '代码', dataIndex: 'code', width: 200 },
    { title: '名称', dataIndex: 'name', width: 220 },
    { title: '说明', dataIndex: 'description', render: (value: string) => value || '—' },
    { title: '状态', dataIndex: 'active', width: 100,
      render: (value: boolean) => <Tag color={value ? 'green' : 'default'}>
        {value ? '启用' : '停用'}</Tag> },
    { title: '来源', dataIndex: 'editable', width: 120,
      render: (value: boolean) => <Tag>{value ? '可维护' : '系统固定'}</Tag> },
    { title:'版本',width:106,render:(_:unknown,row:DefinitionItemRow)=>row.editable?
      <Button size="small" type="link" onClick={()=>setSelected(row)}>版本 {row.version}</Button>:'系统固定' },
    ...(canWrite ? [{
      title: '操作', width: 200,
      render: (_: unknown, row: DefinitionItemRow) => (row.editable ? (
        <Space>
          <Button size="small" onClick={() => {
            setEditing(row);
            setForm({ code: row.code, name: row.name, description: row.description });
          }}>编辑</Button>
          <Button size="small" danger={row.active} onClick={() => void write({
            action: row.active ? 'disable' : 'enable', group: row.group, code: row.code,
            expected_version: row.version,
          }, row.active ? '停用该定义' : '启用该定义')}>
            {row.active ? '停用' : '启用'}
          </Button>
        </Space>
      ) : <Typography.Text type="secondary">由系统发布</Typography.Text>),
    }] : []),
  ];

  return (
    <Page title="标准定义" breadcrumb={['基础配置', '标准定义']}
      description="系统固定词汇与客户可维护分类的唯一来源。固定词汇的代码直接决定校验与容量规则，不可修改；可维护分类只影响标签与筛选。">
      {importing && current?.editable && canWrite && session?.permissions.includes('masterdata.write') &&
        <Modal open title="批量维护定义"
          footer={<Button ref={closeImport} onClick={()=>setImporting(false)}>返回定义清单</Button>} width={840} onCancel={()=>setImporting(false)}>
          <MasterImport key={scopeGeneration+':'+group}
            dictionary={{code:group==='product.category'?'category':group,name:current.name}}
            onDone={async()=>{
              setPage(1);setSearch('');reload();
              // 已提交按钮会被移除，恢复弹窗焦点，保留键盘退出能力。
              closeImport.current?.focus();
            }}/>
        </Modal>}
      {selected&&<DefinitionHistory key={scopeGeneration} row={selected} close={()=>setSelected(undefined)}/>}
      {error && <Alert type="warning" showIcon message={error} style={{ marginBottom: 12 }} />}
      <Card size="small">
        <Tabs
          activeKey={group.startsWith('reason.') ? 'reason' : group}
          onChange={(key) => { setPage(1); setGroup(key); setSearch(''); }}
          items={groups.filter(r=>!r.code.startsWith('reason.'))
            .sort((a,b)=>Number(b.editable)-Number(a.editable)).map((row) => ({ key: row.code, label: row.name }))}
        />
        {policy && policy.group===group && <Alert style={{marginBottom:12}}
          type={policy.required && !policy.available ? 'error' : 'info'}
          message={current?.name+' · '+(policy.required?'必选':'可选')+' · 可用 '+policy.available+' 项 · 版本 '+policy.version}
          description={policy.required && !policy.available
            ? '所有原因均已停用，对应新操作将被拒绝。请启用有效原因或明确调整要求。'
            : '对全企业此用途的新操作生效，包括在办单据的下一次办理。说明和现场凭据仍须按原要求填写。'}
          action={canWrite && <OperationForm key={policy.digest} capabilityId="CAP-CFG-002"
            title={current?.name+' · '+(policy.required?'改为可选':'设为必选')}
            buttonLabel={policy.required?'改为可选':'设为必选'}
            buttonProps={{disabled:loading||!!error||(!policy.required&&!policy.available)}}
            base={{action:'set_requirement',group,required:!policy.required,
              expected_version:policy.version,impact_digest:policy.digest}}
            description={'本次将改变所有仓库及货主的新操作要求。当前可用 '+policy.available+' 项。'+
              (policy.required?'改为可选后允许省略分类。':'所有办理人员须有主数据读取权。停用最后一项不会解除必选。')}
            fields={[{name:'change_reason',label:'变更理由',rules:[{required:true,whitespace:true}],
              render:()=> <Input.TextArea maxLength={300}/>}]} onDone={reload}/>}/>}
        <Space wrap style={{ marginBottom: 12 }}>
          {(group==='reason'||group.startsWith('reason.'))&&
            <Select aria-label="适用业务" value={group} style={{width:185}}
              options={groups.filter(r=>r.code==='reason'||r.code.startsWith('reason.')).map(r=>({
                value:r.code,label:r.code==='reason'?'通用业务原因':r.name,
              }))}
              onChange={g=>{setGroup(g);setPage(1);setSearch('');}}/>}
          <Input.Search allowClear placeholder="搜索代码或名称" style={{ width: 240 }}
            value={search} onChange={(event) => { setPage(1); setSearch(event.target.value); }} />
          <Space size={4}>
            <Typography.Text type="secondary">只显示启用</Typography.Text>
            <Switch checked={activeOnly} onChange={(active) => { setPage(1); setActiveOnly(active); }} size="small" />
          </Space>
          {canWrite && current?.editable && (
            <Button type="primary" onClick={() => {
              setCreating(true);
              setForm({ code: '', name: '', description: '' });
            }}>新增分类</Button>
          )}
          {canWrite && current?.editable && session?.permissions.includes('masterdata.write') &&
            <Button onClick={()=>setImporting(true)}>批量维护</Button>}
          <Button disabled={!current} loading={exporting} onClick={()=>void download()}>导出筛选结果</Button>
          <Typography.Text type="secondary">共 {total} 项</Typography.Text>
        </Space>
        {current && !current.editable && (
          <Alert type="info" showIcon style={{ marginBottom: 12 }}
            message="该组由系统发布，只读"
            description={current.description} />
        )}
        {current?.editable && (
          <Typography.Paragraph type="secondary" style={{ fontSize: 12 }}>
            {current.description} 代码创建后不可修改；停用后历史引用仍可读，但不能用于新的业务操作。
          </Typography.Paragraph>
        )}
        <Table size="small" rowKey={(row) => `${row.group}:${row.code}`} loading={loading}
          dataSource={rows} columns={columns} pagination={{ current: page, pageSize: 25, total,
            showSizeChanger: false, onChange: setPage }} />
      </Card>

      <Modal open={creating || editing !== null} destroyOnClose
        title={editing ? `编辑 ${editing.code}` : '新增分类'}
        onCancel={() => { setCreating(false); setEditing(null); }}
        onOk={() => {
          const payload: Record<string, unknown> = editing
            ? { action: 'update', group: editing.group, code: editing.code,
              name: form.name, description: form.description,
              expected_version: editing.version }
            : { action: 'create', group, code: form.code, name: form.name,
              description: form.description };
          void write(payload, editing ? '保存修改' : '新增分类');
        }}
        okText="提交" cancelText="取消">
        <Space direction="vertical" style={{ width: '100%' }}>
          <Input addonBefore="代码" placeholder="分类代码" value={form.code}
            disabled={Boolean(editing)}
            onChange={(event) => setForm({ ...form, code: event.target.value })} />
          <Input addonBefore="名称" placeholder="分类名称" value={form.name}
            onChange={(event) => setForm({ ...form, name: event.target.value })} />
          <Input.TextArea rows={2} placeholder="说明（可选）" value={form.description}
            onChange={(event) => setForm({ ...form, description: event.target.value })} />
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            分类只用于标签与筛选，不改变库存、容量或过账规则。
          </Typography.Text>
        </Space>
      </Modal>
    </Page>
  );
}
