import { Alert, Button, Descriptions, Input, Modal, Space, Table, Tag, message } from 'antd';
import { useCallback, useEffect, useState } from 'react';
import { request } from '../../api/http';
import { describeError } from '../../api/errors';
import { useSession } from '../../app/session-context';

import type { ApprovalFlow } from '../../api/types';
import { FlowProgress } from '../../components/console/FlowProgress';

type Person = {
  code: string; kind: string; delegator?: string; status: string;
  permissions: string[]; warehouses: number[]; owners: number[];
};
type Review = {
  flow?: ApprovalFlow;
  id: string; requested_by: string; decided_by?: string; note?: string; status: string;
  expires_at: string; people: Person[];
  change: { action: string; target: string; role?: string; permissions?: string[];
    warehouses?: number[]; owners?: number[]; purpose?: string; until?: string };
  role?: { code: string; version: number; permissions: string[] };
  warehouse_names: Record<string, string>; owner_names: Record<string, string>;
};
const actions: Record<string, string> = {
  grant: '授予角色', edit: '修改角色', enable: '启用角色', scope: '扩大授权范围',
  reset: '重置人员密码', rotate: '轮换服务凭证', activate: '启用人员', delegate: '建立代理委托',
};
const states: Record<string, string> = {
  requested: '等待复核', approved: '通过，待原申请人提交', expired: '已过期',
  rejected: '已退回', consumed: '已执行', revoked: '已撤销',
};

export function AccessReviews() {
  const { token, can } = useSession();
  const [rows, setRows] = useState<Review[]>([]);
  const [page, setPage] = useState(1);
  const [total, setTotal] = useState(0);
  const [error, setError] = useState('');
  const [target, setTarget] = useState<Review | null>(null);
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const [revision, refresh] = useState(0);
  const reload = useCallback(() => refresh(n => n + 1), []);
  useEffect(() => {
    const controller = new AbortController();
    setRows([]);
    setError('');
    request<{items: Review[]; total: number}>('/v1/admin/access-reviews?limit=20&offset=' + ((page - 1) * 20),
      { token, signal: controller.signal }).then(({data}) => {
      if (!controller.signal.aborted) { setRows(data.items); setTotal(data.total); }
    }).catch(e => { if (!controller.signal.aborted) setError(describeError(e)); });
    return () => controller.abort();
  }, [page, token, revision]);

  async function decide(approve: boolean, send_back=false) {
    if (!target || busy || !note.trim()) return;
    setBusy(true);
    try {
      const {data}=await request<{status:string}>('/v1/admin/access-reviews/' + target.id + '/decide',
        { method: 'POST', token, body: { approve, note: note.trim(), flow_version: target.flow?.version, send_back } });
      message.success(data.status==='requested'?'已记录意见，等待其他岗位':target.flow && !approve && !send_back?'已拒绝':approve ? '复核已通过，等待原申请人提交' : '申请已退回');
      setTarget(null);
      reload();
    } catch (cause) { message.error(describeError(cause)); setTarget(null); reload(); } finally { setBusy(false); }
  }

  const deciding = can('admin.authorize') && target?.status === 'requested';
  const names = (ids: number[], catalog: Record<string,string>) =>
    ids.map(id => catalog[id] ?? '未识别，请退回复核').join('、') || '无';
  return <Space direction="vertical" style={{width:'100%'}}>
    <Alert showIcon type="info" message="复核通过后，原申请人须在有效期内按原内容重新提交。岗位或范围改变时需要重新复核。"
      action={<Button onClick={reload}>刷新复核记录</Button>} />
    {error && <Alert type="error" message={error} />}
    <Table<Review> rowKey="id" dataSource={rows} pagination={{current:page, pageSize:20,
      total, onChange:setPage, showSizeChanger:false}} columns={[
      {title:'申请人', dataIndex:'requested_by'},
      {title:'事项', render:(_,r)=>actions[r.change.action]},
      {title:'对象', render:(_,r)=>r.change.target},
      {title:'角色', render:(_,r)=>r.role?.code ?? '—'},
      {title:'状态', render:(_,r)=><Tag>{r.flow?.state==='rejected'?'已拒绝':states[r.status]}{r.flow?.overdue?' · 已超时':''}</Tag>},
      {title:'有效期至', render:(_,r)=>new Date(r.expires_at).toLocaleString()},
      {title:'操作', render:(_,r)=><Button onClick={()=>{setNote('');setTarget(r);}}>核对详情</Button>},
    ]} />
    <Modal title="授权影响核对" width={740} open={!!target} onCancel={()=>setTarget(null)}
      footer={deciding ? <Space>
        <Button disabled={!note.trim()} loading={busy} onClick={()=>void decide(false,!!target?.flow)}>退回申请</Button>
        {target?.flow && <Button danger disabled={!note.trim()} loading={busy} onClick={()=>void decide(false)}>拒绝</Button>}
        <Button type="primary" disabled={!note.trim()} loading={busy} onClick={()=>void decide(true)}>通过复核</Button>
      </Space> : null}>
      {target && <>
        <FlowProgress flow={target.flow} />
        <Descriptions bordered size="small" column={1}>
          <Descriptions.Item label="申请">{target.requested_by} · {actions[target.change.action]} · {target.change.target}</Descriptions.Item>
          {target.role && <Descriptions.Item label="角色及当前权限">{target.role.code} · 第 {target.role.version} 版 · {target.role.permissions.join('、')}</Descriptions.Item>}
          {target.change.permissions && <Descriptions.Item label="调整后权限">{target.change.permissions.join('、')}</Descriptions.Item>}
          {target.change.warehouses && <Descriptions.Item label="调整后范围">
            仓库 {names(target.change.warehouses,target.warehouse_names)} · 货主 {names(target.change.owners ?? [],target.owner_names)}
          </Descriptions.Item>}
          {target.change.action === 'delegate' && <Descriptions.Item label="委托用途与期限">
            {target.change.purpose || '未填写'} · {target.change.until || '无期限'}</Descriptions.Item>}
          {target.people.map(person=><Descriptions.Item key={person.code} label={'受影响账号 ' + person.code}>
            {person.delegator && <>委托人 {person.delegator} · </>}
            {person.status === 'active' ? '启用' : '停用'} · 仓库 {names(person.warehouses,target.warehouse_names)} · 货主 {names(person.owners,target.owner_names)}
            <div>原权限 {person.permissions.join('、') || '无'}</div>
          </Descriptions.Item>)}
          {target.decided_by && <Descriptions.Item label="复核意见">{target.decided_by} · {target.note}</Descriptions.Item>}
        </Descriptions>
        {deciding && <Input.TextArea placeholder="填写复核意见" maxLength={200} value={note}
          onChange={event=>setNote(event.target.value)} />}
      </>}
    </Modal>
  </Space>;
}
