import { Alert, Card, Space, Tag, Timeline } from 'antd';
import type { ApprovalFlow } from '../../api/types';

const states: Record<string,string> = {
  pending:'等待处理', waiting:'已批准，等待业务执行', done:'已核销', revoked:'已撤销',
  expired:'已过期', returned:'已退回，修改后重新申请', rejected:'已拒绝',
};
const events: Record<string,string> = {
  start:'发起', arrived:'进入', agree:'同意', execute:'转原业务执行', consumed:'已核销',
  takeover:'超时接管',shipped:'越库发运',requested:'待作业',stored:'已上架',released:'已放行',split:'分拆份额',inherited:'承接原份额',
  quality:'质量变化',incident:'关联异常',closed:'异常结案',crossdock:'越库执行',
  notify:'业务通知', decision:'判断分支', revoked:'撤销', returned:'退回', rejected:'拒绝',
};

export function FlowProgress({flow}:{flow?: ApprovalFlow | null}) {
  if (!flow) return null;
  return <Card size="small" title={'流程第 '+flow.revision+' 版 · '+flow.title} extra={<Tag color={flow.state==='pending'?'blue':'default'}>{flow.ready!==undefined&&flow.state==='waiting'?'待作业实绩':
          flow.ready!==undefined&&flow.state==='done'?'已完成':states[flow.state]}</Tag>}>
    {flow.pending.length>0 && <Space wrap>
      {flow.join==='all'?'待全部签核':'待任一签核'}
      {flow.pending.map(p=><Tag key={p.index}>{p.role} {p.person ?? '· 符合资格的在岗人员'}{p.backup&&' · 超时接管 '+p.backup}</Tag>)}
    </Space>}
    {flow.due_at && <Alert type={flow.overdue?'warning':'info'} showIcon
      message={(flow.overdue?'已超时，请联系指定接管人或原岗位人员 · ':'提醒时间 ')+new Date(flow.due_at).toLocaleString()} />}
    <Timeline style={{marginTop:20}} items={flow.history.map(e=>({
      color:e.action==='agree'?'green':e.action==='notify'?'orange':'blue',
      children:<>{events[e.action]} · {e.title} · {e.actor} · {new Date(e.at).toLocaleString()}
        {e.note && <div>{e.note}</div>}</>,
    }))} />
  </Card>;
}
