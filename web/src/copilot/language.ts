// Only translate schema fields and controlled values. Never translate an operator's
// material code, warehouse code, lot, person, reason or a free-text business value.
export const names: Record<string,string> = {
  'CAP-CFG-007':'维护往来单位','CAP-CNT-014':'分派盘点任务','CAP-DOC-002':'入库单审核申请',
  'CAP-DOC-003':'出库单审核申请','CAP-DOC-009':'生产需求审核申请','CAP-HU-008':'新增容器类型',
  'CAP-HU-009':'登记载具','CAP-IE-001':'补货评估与派工','CAP-IN-012':'审批后短收关闭',
  'CAP-IN-014':'到货预约','CAP-MD-009':'包装规格','CAP-MD-010':'单位换算','CAP-MD-011':'新增批次',
  'CAP-MV-003':'创建调拨任务','CAP-OUT-014':'波次计划','CAP-OUT-016':'未发原因',
  'CAP-PA-004':'创建上架任务','CAP-PROD-002':'生产需求','CAP-PROD-005':'生产备料',
  'CAP-RES-008':'仓储资源','CAP-RES-011':'移除与可达性','CAP-RET-001':'客户退货',
  'CAP-TASK-008':'分派仓储任务','CAP-WEB-010':'创建发运单','CAP-WEB-012':'关闭已发订单',
  'CAP-WEB-013':'下达入库单','CAP-WEB-015':'新建移库或调拨单','CAP-WEB-016':'新增处理单元',
  'CAP-WEB-017':'创建月台或暂存位','CAP-PA-006':'核实上架进度',
  access:'存取方式',account_id:'岗位账号',active:'在用',aisle_id:'巷道',allow_held:'允许冻结量',
  allowed_carrier_types:'允许载具类型',batch_qty:'批量',batch_tracked:'启用批次',binding_id:'装载绑定',
  can_hold:'允许承载',capacity:'容量',capacity_l:'容量（升）',capacity_uom:'容量单位',carrier_code:'载具编码',
  carrier_id:'载具',carrier_ref:'承运参考',carrier_type:'载具类型',custody:'保管责任',customer_ref:'客户参考',
  decimals_allowed:'允许小数',demand_ids:'需求清单',destination:'目的地',device:'设备',dispatch_mode:'下达方式',
  dock_id:'月台',document_id:'单据',enabled:'启用',event_no:'事件编号',expected_assignee:'当前执行人',
  expected_at:'预计时间',expected_version:'核实版本',expiry_date:'失效日期',factor:'换算系数',
  from_location_id:'来源库位',from_uom:'原单位',height_cm:'高（厘米）',hu_code:'容器编码',hu_id:'容器',
  hu_type:'容器类型',identity_id:'库存身份',inbound_order_id:'入库单',inspection_required:'需要检验',
  length_cm:'长（厘米）',level_no:'层号',levels:'层数',limit:'每页数量',line_no:'行号',linked_owner_id:'关联货主',
  linked_owner_ids:'关联货主',location_id:'库位',location_ids:'库位清单',location_type_id:'库位类型',
  manufactured_on:'生产日期',max_bearing_weight_kg:'最大承重（千克）',max_capacity_l:'最大容量（升）',
  max_volume_l:'最大体积（升）',max_weight:'最大重量',max_weight_kg:'最大重量（千克）',min_level:'最低水位',
  min_remaining_days:'最少剩余天数',mixing:'混放',mixing_policy:'混放策略',model:'型号',new_hu_id:'新容器',
  notice_id:'到货通知',notice_no:'通知单号',offset:'已跳过条数',order_ids:'订单清单',packages:'包装',
  params:'作业参数',parent_hu_id:'外层容器',pick_sequence:'拣货顺序',piece_id:'实物件',plan_id:'计划',
  policy:'策略',priority:'优先级',promised_at:'承诺时间',qty_per:'单位用量',rack_id:'货架',receipt_id:'收货单',
  ref_code:'关联编码',required_at:'需求时间',restriction_kind:'限制类型',review_threshold:'复核阈值',
  revision:'修订号',roles:'角色',rule_id:'规则',rule_version:'规则版本',safety_stock:'安全库存',
  sample_size:'抽样数量',scope_kind:'盘点范围',search:'检索内容',serial:'序列号',serial_controlled:'启用序列管理',
  serial_pins:'指定序列',shipment_id:'发运单',shipment_line_id:'发运行',shipment_no:'发运单号',site_id:'站点',
  source_hu_ids:'来源容器',sscc:'物流单元编码',storage_mode:'存储模式',supplier_lot:'供应商批号',
  supplier_ref:'供应商参考',tare_weight_kg:'皮重（千克）',target_hu_id:'目标容器',target_level:'目标水位',
  task_id:'任务',timezone:'时区',to_hu_id:'转入容器',to_location_id:'目标库位',to_uom:'目标单位',
  to_warehouse_id:'目标仓库',unit_net_weight_kg:'单位净重（千克）',unit_volume_l:'单位体积（升）',
  version:'版本',wave_id:'波次',wave_no:'波次号',width_cm:'宽（厘米）',window_end:'窗口截止时间',
  product:'物料',product_name:'物料名称',required_qty:'需求量',outbound_order_id:'出库单',
  note:'备注',comment:'意见',description:'说明',value:'取值',result:'结果',
};
const labels:Record<string,string>={
  submit:'送审',withdraw:'撤回',remind:'催办',revise:'修订',cancel:'取消',release:'下达',register:'登记',
  evaluate:'评估',create_task:'生成任务',prepare:'备料',plan:'制定计划',create:'新增',create_lot:'新增批次',
  create_aisle:'新增巷道',create_rack:'新增货架',create_workstation:'新增工位',create_removal_task:'创建移除任务',
  add_orders:'添加订单',remove_order:'移除订单',preview:'预览',internal:'库内',cross_warehouse:'跨仓',
  location_type:'库位类型',warehouse:'仓库',site:'站点',zone:'库区',location:'库位',owner:'货主',uom:'单位',
  checked:'核验下达',direct:'直接下达',in_transit:'在途',wms:'仓储管理',mes:'生产系统接管',
  full:'全盘',cycle:'循环盘点',spot:'抽盘',staging:'暂存',dock:'月台',bulk:'散存',ground:'地面',
  mixed:'允许混放',urgent:'紧急',normal:'普通',product:'物料',id:'标识','product.id':'物料标识',
};
const controlled=new Set(['action','entity','kind','access','mixing','priority','dispatch_mode','custody','scope_kind','path','storage_mode']);
export function businessValue(field:string,value:unknown){
  if(typeof value==='boolean')return value?'是':'否';
  if(typeof value==='string'&&controlled.has(field)&&Object.hasOwn(labels,value))return labels[value];
  return String(value??'—');
}
