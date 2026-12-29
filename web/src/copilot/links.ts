/** Route only verified tool results. No URLs or HTML from the model. */
type Data = Record<string, unknown>;
function values(block: unknown): Data[] {
  const rows = (block as Data | null)?.rows;
  return Array.isArray(rows) ? rows.filter(row => row && typeof row === 'object') : [];
}
interface Destination {
  label: string;
  to: string;
  warehouseId?: number;
  ownerId?: number;
}

export function links(event: {kind:string;key?:string;payload?:Data;result?:Data;approval?:string}): Destination[] {
  if (event.kind==='approval' && event.approval) {
    return [{label:'查看审批',to:'/approvals/'+encodeURIComponent(event.approval)}];
  }
  if (event.kind!=='tool') return [];
  const refs = new Map<string, Destination>();
  const data = event.result;
  const key = event.key ?? '';
  const orders = key.startsWith('CAP-IN-') || key==='CAP-WEB-001' ? '/inbound' :
    key.startsWith('CAP-OUT-') || key==='CAP-WEB-002' || key==='CAP-WEB-014' ? '/outbound' :
    key.startsWith('CAP-PROD-') ? '/production' : undefined;
  for(const r of [event.payload,data,...values(data),...values(data?.orders),...values(data?.receipts)]){
    if (!r) continue;
    const wh = r.warehouse_id ?? event.payload?.warehouse_id;
    const owner = r.owner_id ?? event.payload?.owner_id;
    const add = (label:string, to:string) => {
      const link: Destination = {label,to};
      if (typeof wh==='number') link.warehouseId=wh;
      if (typeof owner==='number') link.ownerId=owner;
      refs.set(JSON.stringify([to,link.warehouseId,link.ownerId]),link);
    };
    if (key==='CAP-RPT-023'||key==='CAP-RPT-024'||key==='CAP-RPT-025') add('报表设计','/reports?view=designer');
    if (key==='CAP-RPT-026') add('企业对账','/reports?view=statements');
    if (key==='CAP-ALR-001') add('预警中心','/alerts');
    if (key==='CAP-CFG-005') add('实施检查','/config');
    if (key==='CAP-AUD-003'&&event.payload?.action==='events') add('业务事件','/reports?view=events');
    if (typeof r.task_no==='string') add('任务 '+r.task_no, '/tasks?search='+encodeURIComponent(r.task_no));
    if (orders && typeof r.order_no==='string') add('单据 '+r.order_no,orders+'?search='+encodeURIComponent(r.order_no));
    if (key==='CAP-WEB-001' && typeof r.receipt_no==='string'){
      add('收货 '+r.receipt_no,'/inbound?tab=receipts&search='+encodeURIComponent(r.receipt_no));
    }
    if (Number.isSafeInteger(r.location_id)) add('库存 '+(r.location_code??'明细'),'/inventory?location_id='+r.location_id);
  }
  return [...refs.values()];
}
