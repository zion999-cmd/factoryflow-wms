import { Button, Card, Col, Input, Row, Segmented, Space, Tag, Typography } from 'antd';
import { ArrowRightOutlined } from '@ant-design/icons';
import { useState } from 'react';
import { Link } from 'react-router-dom';
import { Page } from '../../components/Page';
import { useSession } from '../../app/session-context';
import { useCapabilityRead } from '../../components/console/useCapabilityRead';
import type { OnboardingTemplate } from '../../api/config';

type Destination = {
  name:string; route:string; required:string[]; depends:string; outcome:string; modes?:string[];
};

const destinations:Destination[]=[
  {name:'工厂与物料',route:'/masterdata',required:['masterdata.read'],
    depends:'先确定货主、仓库、计量单位',outcome:'建立仓储结构、物料档案与包装换算'},
  {name:'分类与业务词汇',route:'/config/definitions',required:['masterdata.read'],
    depends:'物料建档前确认分类',outcome:'管理启用状态、核对版本与使用范围'},
  {name:'质量转换规则',route:'/config/quality',required:['return.quality'],
    depends:'仓库、质量岗位和审批人已确定',outcome:'核对本仓转换方向及审批要求，预览变更并发布'},
  {name:'客户与供应商',route:'/config/partners',required:['masterdata.read'],
    depends:'已有货主',outcome:'选择伙伴角色与货主关系，核对单据引用'},
  {name:'仓库与实物约束',route:'/designer',required:['designer.read'],
    depends:'已有仓库与功能区',outcome:'配置库位、容量、承重、混放与标签'},
  {name:'权限与岗位',route:'/admin',required:['admin.identity'],
    depends:'仓库与货主明确',outcome:'复制岗位、分配人员与范围，敏感授权交由独立岗位复核'},
  {name:'企业流程',route:'/config/flows',required:['config.manage','*.global'],
    depends:'拥有全局配置权限，已设立独立岗位',outcome:'编排审批及收货步骤，模拟条件分支，按版本发布'},
  {name:'单据审核路径',route:'/approvals',required:['config.manage'],
    depends:'已建立审批岗位',outcome:'进入审批规则，选择仓库、货主与单据类型，核对生效影响'},
  {name:'作业规则与排程',route:'/strategy',required:['stock.read'],
    depends:'库位、库存与责任岗位已确认',outcome:'配置上架、路由、补货、波次与值守'},
  {name:'外部系统与字段映射',route:'/integration',required:['integration.read'],
    depends:'已分配服务账号和作用范围',outcome:'核实权威来源，校验映射、消息与对账',
    modes:['企业集成','自动化协同']},
  {name:'作业任务与交接',route:'/tasks',required:['task.read'],
    depends:'已确认执行人及设备边界',outcome:'核对作业分派、实际交接与异常接管',modes:['自动化协同']},
];

export function ConfigurationCenter() {
  const {canAll}=useSession();
  const [mode,setMode]=useState('独立运行');
  const [search,setSearch]=useState('');
  const templates=useCapabilityRead<{templates:OnboardingTemplate[]}>('CAP-CFG-005',
    canAll(['masterdata.read'])?{action:'list_templates'}:null);
  const list=destinations.filter(d=>(!d.modes||d.modes.includes(mode))&&
    (d.name+d.depends+d.outcome).includes(search.trim()));
  return <Page title="配置中心" breadcrumb={['基础配置','配置中心']}
    description="先选运行模式和工厂类型，再按依赖完成建档、仓储布局和岗位配置。这里的选择只调整实施指引。">
    <Space direction="vertical" size={18} style={{width:'100%'}}>
      <Segmented options={['独立运行','企业集成','自动化协同']} value={mode} onChange={setMode}/>
      <Row gutter={[14,14]}>
        {templates.data?.templates.filter(t=>['process-plant','discrete-plant','mixed-warehouse'].includes(t.code))
          .map(t=><Col key={t.code} xs={24} lg={8}>
            <Card title={t.name} size="small">
              <Typography.Paragraph>{t.description}</Typography.Paragraph>
              <Space wrap size={[0,5]}>{t.areas.map(a=><Tag key={a.code}>{a.name}</Tag>)}</Space>
              <div style={{marginTop:16}}><Link to={'/config/onboarding?template='+t.code+'&mode='+encodeURIComponent(mode)}>
                使用{t.name}模板 <ArrowRightOutlined/></Link></div>
            </Card>
          </Col>)}
      </Row>
      {templates.error&&<Typography.Text type="danger">{templates.error}</Typography.Text>}
      <Input.Search allowClear placeholder="按配置或依赖查找" value={search}
        onChange={e=>setSearch(e.target.value)} style={{maxWidth:380}}/>
      <Row gutter={[14,14]}>{list.map(d=><Col key={d.route} xs={24} md={12} xl={8}>
        <Card size="small" title={d.name} extra={canAll(d.required)?<Link to={d.route}>进入配置</Link>:<Tag>联系对应岗位</Tag>}>
          <Typography.Text type="secondary">{d.depends}</Typography.Text>
          <div>{d.outcome}</div>
        </Card>
      </Col>)}</Row>
      {!list.length&&<p>当前模式下没有匹配项，请更换搜索词。</p>}
      {canAll(['masterdata.read'])&&<Link to="/config/onboarding"><Button>导入资料、检查配置与期初建账</Button></Link>}
    </Space>
  </Page>;
}
