/**
 * Warehouse console API (P0006.3).
 *
 * Two kinds of call, kept apart on purpose:
 *
 * - **console reads** (`CAP-WEB-*`) page a *range* of documents, filtered in SQL server-side.
 *   They go through `invokeRead`, so a failed list cannot leave a phantom "unknown submission".
 * - **business writes** stay the standard capabilities, submitted through `useSubmission().write()`
 *   with one stable `command_ref` and no local state machine.
 *
 * Nothing here recomputes a business rule: quantities, availability, progress and legal states all
 * come from the server. The console decides *what to show*, never *what is true*.
 */
import { invokeRead } from './commands';

export interface QtyByUom {
  uom: string;
  qty: string;
}

export interface ConsolePage<T> {
  total: number;
  offset: number;
  limit: number;
  rows: T[];
}

export type Filters = Record<string, unknown>;

function clean(filters: Filters): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  for (const [key, value] of Object.entries(filters)) {
    if (value === undefined || value === null || value === '') continue;
    if (Array.isArray(value) && value.length === 0) continue;
    out[key] = value;
  }
  return out;
}

// ------------------------------------------------------------------ documents
export interface DocumentLine {
  min_remaining_days?: number;
  quality_status?: string | null;
  serial_no?: string | null;
  hu_code?: string | null;
  confirmed_by?: string | null;
  confirmation_note?: string | null;
  serial_required?: boolean;
  pick_difference?: string | null;
  short_reason?: string | null;
  line_no: number;
  product_id: number;
  sku: string | null;
  name: string | null;
  uom: string;
  state: string;
  lot_code?: string | null;
  expected_qty?: string;
  received_qty?: string;
  arrived_qty?: string;
  accepted_qty?: string;
  notice_no?: string;
  planned_qty?: string;
  suggested_receipt?: string;
  putaway?: { pending: string; claimed: string; done: string; crossdocked?: string } | null;
  unstocked_qty?: string;
  cumulative_qty?: string;
  rejected_qty?: string;
  undecided_qty?: string;
  serial_controlled?: boolean;
  inspection_required?: boolean;
  batch_tracked?: boolean;
  qty?: string;
  allocated_qty?: string;
  picked_qty?: string;
  shipped_qty?: string;
  short_qty?: string;
  waived_qty?: string;
  unallocated_qty?: string;
  unpicked_reserved_qty?: string;
  ready_to_pick_qty?: string;
  remaining_qty?: string;
  from_code?: string | null;
  to_code?: string | null;
  suggested_code?: string | null;
  actual_code?: string | null;
  identity_id?: number | null;
  hu_id?: number | null;
  allocations?: AllocationRow[];
  staged?: StagedRow[];
  packing_units?: number;
  transit?: TransitRow[];
  confirmed_at?: string | null;
  posted_at?: string | null;
  /** task lines only */
  confirmed_qty?: string;
  posted_qty?: string;
}

export interface AllocationRow {
  crossdock?: boolean;
  id: number;
  identity_id: number;
  location_id: number;
  hu_id: number | null;
  qty: string;
  picked_qty: string;
  shipped_qty: string;
  state: string;
}

export interface StagedRow {
  staging_code?: string | null;
  hu_code?: string | null;
  lot_code?: string | null;
  serial_no?: string | null;
  packing_code?: string | null;
  packing_state?: string | null;
  draft_no?: string | null;
  id: number;
  staging_location_id: number;
  identity_id: number;
  hu_id: number | null;
  packing_unit_id: number | null;
  qty: string;
  shipped_qty: string;
  state: string;
}

export interface TransitRow {
  qty: string;
  state: string;
  started_at: string | null;
  confirmed_at: string | null;
  close_reason: string | null;
}

export interface InboundOrderRow {
  partner?: import('./config').OrderPartner | null;
  id: number;
  order_no: string;
  warehouse_id: number;
  owner_id: number;
  owner_code: string | null;
  kind: string;
  state: string;
  supplier_ref: string | null;
  note: string | null;
  created_at: string | null;
  dispatched_at: string | null;
  closed_at: string | null;
  line_count: number;
  expected_by_uom: QtyByUom[];
  received_by_uom: QtyByUom[];
  open_lines: number;
  lines: DocumentLine[];
}

export interface ReceiptRow {
  order_no: string;
  id: number;
  receipt_no: string;
  inbound_order_id: number;
  warehouse_id: number;
  owner_id: number;
  owner_code: string | null;
  kind: string;
  state: string;
  supplier_ref: string | null;
  dock_location_id: number | null;
  note: string | null;
  created_at: string | null;
  arrived_at: string | null;
  received_at: string | null;
  closed_at: string | null;
  expected_by_uom: QtyByUom[];
  arrived_by_uom: QtyByUom[];
  accepted_by_uom: QtyByUom[];
  open_variances: number;
  pending_putaway: number;
  lines: DocumentLine[];
}

export interface ShipmentRow {
  checks: {
    action: 'verify' | 'load' | 'unload'; actor: string; at: string; revision: number;
    note: string | null; transport_ref: string | null;
    observed: { line_no: number; sku: string; qty: string; packing_code?: string;
      hu_code?: string; lot_code?: string; serial_no?: string }[] | null;
  }[];
  id: number;
  shipment_no: string;
  state: string;
  carrier_ref: string | null;
  created_at: string | null;
  shipped_at: string | null;
  lines: { line_no: number; binding_id: number; identity_id: number; hu_id: number | null; qty: string; state: string }[];
}

export interface RemainderLine {
  line_no: number; sku: string; qty: string; uom: string; shipped: string;
  remaining: string; unreserved: string; held: string;
}

export type PutbackLine = {
  step: number; line_no: number; sku: string; qty: string; uom: string;
  from_code: string; to_code: string; hu_code: string | null; lot_code: string | null; serial_no: string | null;
};

export interface OutboundOrderRow {
  partner?: import('./config').OrderPartner | null;
  dispatch_mode: 'direct' | 'checked';
  dispositions: {
    actor: string; at: string; action: 'stop' | 'reopen' | 'discard_plan' | 'putback'; returns: PutbackLine[];
    previous_close: string | null; reason: string; lines: RemainderLine[];
  }[];
  promised_at: string | null;
  priority: 'normal' | 'urgent';
  id: number;
  order_no: string;
  warehouse_id: number;
  owner_id: number;
  owner_code: string | null;
  customer_ref: string | null;
  state: string;
  staging_location_id: number | null;
  staging_code: string | null;
  note: string | null;
  created_at: string | null;
  closed_at: string | null;
  demand_by_uom: QtyByUom[];
  allocated_by_uom: QtyByUom[];
  picked_by_uom: QtyByUom[];
  shipped_by_uom: QtyByUom[];
  short_by_uom: QtyByUom[];
  lines: DocumentLine[];
  shipments: ShipmentRow[];
}

export interface PutawayDemandRow {
  flow?:import('./types').ApprovalFlow;
  warehouse_id: number;
  line_no: number;
  hu_code: string | null;
  lot_code: string | null;
  serial_no: string | null;
  suggested_code: string | null;
  suggested_reason: string | null;
  id: number;
  receipt_id: number | null;
  receipt_no: string | null;
  receipt_line_id: number | null;
  location_id: number | null;
  location_code: string | null;
  identity_id: number;
  product_id: number | null;
  sku: string | null;
  name: string | null;
  owner_id: number | null;
  owner_code: string | null;
  quality_status: string | null;
  hu_id: number | null;
  qty: string;
  uom: string;
  state: string;
  created_at: string | null;
}

export interface InboundConsole {
  orders: ConsolePage<InboundOrderRow>;
  receipts: ConsolePage<ReceiptRow>;
  demand_queue: { total: number; rows: PutawayDemandRow[] };
}

export async function loadInbound(
  token: string | null, filters: Filters,
): Promise<InboundConsole> {
  const envelope = await invokeRead<InboundConsole>(token, 'CAP-WEB-001', clean(filters));
  return envelope.result;
}

export async function loadOutbound(
  token: string | null, filters: Filters,
): Promise<ConsolePage<OutboundOrderRow>> {
  const envelope = await invokeRead<ConsolePage<OutboundOrderRow>>(
    token, 'CAP-WEB-002', clean(filters));
  return envelope.result;
}

// ------------------------------------------------------------------ stock
export interface StockRow {
  product_version?: number;
  supplier_lot: string | null;
  manufactured_on: string | null;
  expiry_date: string | null;
  business_date: string;
  entered_at: string | null;
  remaining_days: number | null;
  lot_reason: string | null;
  identity_id: number;
  location_id: number;
  location_code: string | null;
  location_kind: string | null;
  zone_id: number | null;
  zone_code: string | null;
  warehouse_id: number;
  product_id: number;
  sku: string | null;
  product_name: string | null;
  owner_id: number | null;
  owner_code: string | null;
  quality_status: string | null;
  hu_id: number | null;
  hu_code: string | null;
  lot_code: string | null;
  serial_no: string | null;
  uom: string;
  on_hand: string;
  reserved: string;
  held: string;
  protected_free: string;
  allocatable: string;
  allocatable_reason: string | null;
  other_locations: number;
  updated_at: string | null;
  allocatable_override: boolean;
}

export interface StockPage extends ConsolePage<StockRow> {
  range_on_hand_by_uom: QtyByUom[] | null;
}

export async function loadStock(token: string | null, filters: Filters): Promise<StockPage> {
  const envelope = await invokeRead<StockPage>(token, 'CAP-WEB-003', clean(filters));
  return envelope.result;
}

// ------------------------------------------------------------------ tasks
export interface TaskRow {
  loss_actions?: ('mark_lost' | 'write_off_loss' | 'restore_loss')[];
  receipt_no?: string | null;
  id: number;
  task_no: string;
  kind: string;
  warehouse_id: number;
  state: string;
  priority: number;
  source_type: string | null;
  source_id: number | null;
  assigned_to: string | null;
  device: string | null;
  note: string | null;
  created_at: string | null;
  assigned_at: string | null;
  started_at: string | null;
  confirmed_at: string | null;
  posted_at: string | null;
  closed_at: string | null;
  cancelled_at: string | null;
  cancel_reason: string | null;
  line_count: number;
  confirmed_lines: number;
  posted_lines: number;
  lines: DocumentLine[];
}

export async function loadTasks(token: string | null, filters: Filters): Promise<ConsolePage<TaskRow>> {
  const envelope = await invokeRead<ConsolePage<TaskRow>>(token, 'CAP-WEB-004', clean(filters));
  return envelope.result;
}

// ------------------------------------------------------------------ counting
export interface CountIdentity {
  sku: string; owner: string; lot: string | null; serial: string | null;
  hu: string | null; quality: string;
}

export interface CountVarianceRow {
  identity: CountIdentity | null;
  id: number;
  location_id: number;
  location_code: string | null;
  identity_id: number;
  book_qty: string;
  counted_qty: string;
  delta: string;
  uom: string;
  state: string;
  reason_code: string | null;
  reviewed_by: string | null;
  reviewed_at: string | null;
  adjustments: {
    id: number; state: string; qty_delta: string; approved_by: string | null;
    command_ref: string | null; created_at: string | null; posted_at: string | null;
  }[];
}

export interface CountPlanItemRow {
  identity: CountIdentity | null;
  id: number;
  location_id: number;
  location_code: string | null;
  identity_id: number | null;
  product_id: number | null;
  uom: string | null;
  state: string;
  empty_location_check: boolean;
}

export interface CountPlanRow {
  open_variance_count: number;
  id: number;
  plan_no: string;
  warehouse_id: number;
  zone_id: number | null;
  method: string;
  scope_kind?: string | null;
  policy?: string | null;
  product_id?: number | null;
  sample_size?: number | null;
  assigned_to?: string | null;
  assigned_at?: string | null;
  claimed_at?: string | null;
  state: string;
  review_threshold: string;
  note: string | null;
  created_at: string | null;
  closed_at: string | null;
  scope_count: number;
  open_scope_count: number;
  result_count: number;
  item_count?: number;
  counted_item_count?: number;
  pending_item_count?: number;
  items?: CountPlanItemRow[];
  scopes: { id: number; location_id: number; location_code: string | null; identity_id: number | null; identity: CountIdentity | null;
    state: string; frozen: boolean; released_at: string | null }[];
  results: { id: number; scope_id: number; location_id: number; location_code: string | null;
    identity_id: number | null; identity: CountIdentity | null; round: number; book_qty: string; counted_qty: string; uom: string;
    counted_by: string; evidence_ref: string | null; state: string; created_at: string | null }[];
  variances: CountVarianceRow[];
}

export async function loadCounts(token: string | null, filters: Filters): Promise<ConsolePage<CountPlanRow>> {
  const envelope = await invokeRead<ConsolePage<CountPlanRow>>(token, 'CAP-WEB-005', clean(filters));
  return envelope.result;
}

/** 盘点执行工作台（盲盘）：不含账面数量与差异。 */
export interface CountWorklistItem {
  item_id: number | null;
  location_id: number;
  location_code: string | null;
  identity_id: number | null;
  product_id: number | null;
  sku: string | null;
  product_name: string | null;
  lot_code: string | null;
  serial_no: string | null;
  quality_status: string | null;
  hu_code: string | null;
  uom: string | null;
  state: string;
  result: { result_id: number; counted_qty: string; uom: string | null; round: number;
    evidence_ref: string | null; counted_by: string; created_at: string | null } | null;
}

export interface CountWorklist {
  plan?: { id: number; plan_no: string; state: string; warehouse_id: number;
    scope_kind: string; policy: string; assigned_to: string | null; claimed_at: string | null };
  plans?: { id: number; plan_no: string; state: string; assigned_to: string | null;
    claimed_at: string | null; expected_items: number; counted_items: number;
    pending_items: number; mine: boolean }[];
  progress?: { expected_items: number; counted_items: number; pending_items: number };
  items?: CountWorklistItem[];
  found?: CountWorklistItem[];
}

export async function loadCountWorklist(
  token: string | null, payload: Record<string, unknown>,
): Promise<CountWorklist> {
  const envelope = await invokeRead<CountWorklist>(token, 'CAP-CNT-012', clean(payload));
  return envelope.result;
}

export interface CountProgress {
  recovery_issue?: string | null;
  plan_id: number;
  plan_no: string;
  state: string;
  progress: { expected_items: number; counted_items: number; pending_items: number;
    found_items: number; revised_items: number };
  waiting: { recount: number; review: number; approval: number; posting: number };
  accuracy: { uom: string; counted_items: number; accurate_items: number;
    accuracy_percent: string | null }[];
  accuracy_percent: string | null;
}

export async function loadCountProgress(
  token: string | null, planId: number,
): Promise<CountProgress> {
  const envelope = await invokeRead<CountProgress>(token, 'CAP-CNT-013', { plan_id: planId });
  return envelope.result;
}

// ------------------------------------------------------------------ returns
export interface ReturnOrderRow {
  id: number;
  order_no: string;
  warehouse_id: number;
  owner_id: number;
  shipment_id: number | null;
  customer_ref: string | null;
  state: string;
  note: string | null;
  created_at: string | null;
  closed_at: string | null;
  expected_by_uom: QtyByUom[];
  received_by_uom: QtyByUom[];
  lines: DocumentLine[];
}

export interface ReverseDocumentRow {
  id: number;
  doc_no: string;
  kind: string;
  warehouse_id: number;
  receipt_id: number | null;
  source_ref: string | null;
  state: string;
  reason: string | null;
  approval_grant_id: string | null;
  approved_by: string | null;
  created_at: string | null;
  posted_at: string | null;
  qty_by_uom: QtyByUom[];
  lines: {
    line_no: number; identity_id: number; location_id: number | null; hu_id: number | null;
    qty: string; uom: string; state: string;
  }[];
}

export async function loadReturns(token: string | null, filters: Filters): Promise<{
  returns: ConsolePage<ReturnOrderRow>; reverse_documents: ConsolePage<ReverseDocumentRow>;
}> {
  const envelope = await invokeRead<{
    returns: ConsolePage<ReturnOrderRow>; reverse_documents: ConsolePage<ReverseDocumentRow>;
  }>(token, 'CAP-WEB-006', clean(filters));
  return envelope.result;
}

// ------------------------------------------------------------------ movements
export interface TransferRow {
  id: number;
  order_no: string;
  warehouse_id: number;
  warehouse_code: string | null;
  to_warehouse_id: number;
  to_warehouse_code: string | null;
  kind: string;
  state: string;
  reason: string | null;
  note: string | null;
  created_at: string | null;
  closed_at: string | null;
  qty_by_uom: QtyByUom[];
  lines: DocumentLine[];
  variances: {
    id: number; kind: string; state: string; expected_qty: string; arrived_qty: string;
    short_qty: string; uom: string; reason: string | null;
    recorded_at: string | null; resolved_at: string | null;
  }[];
  tasks: { id: number; task_no: string; kind: string; state: string; assigned_to: string | null;
    routes: { line_no: number; sku: string; uom: string; source_code: string; dispatched: string;
      posted: string; confirmed: string; returned: string; remaining: string; state: string; evidence?: string }[];
  }[];
}

export async function loadMovements(token: string | null, filters: Filters): Promise<ConsolePage<TransferRow>> {
  const envelope = await invokeRead<ConsolePage<TransferRow>>(token, 'CAP-WEB-007', clean(filters));
  return envelope.result;
}

// ------------------------------------------------------------------ pickers
export type PickerKind =
  | 'product' | 'owner' | 'uom' | 'lot' | 'serial' | 'location' | 'hu' | 'document'
  | 'outbound' | 'receiving_dock' | 'zone';

export interface PickerRow {
  product_version?: number;
  id: number;
  code: string;
  label: string;
  uom?: string;
  owner_id?: number;
  warehouse_id?: number;
  kind?: string;
  zone_id?: number;
  capacity?: string | null;
  capacity_uom?: string | null;
  status?: string;
  location_id?: number | null;
  hu_type_code?: string;
  batch_tracked?: boolean;
  serial_policy?: string;
  inspection_required?: boolean;
  decimals_allowed?: boolean;
  product_id?: number;
  blocked?: boolean;
  expiry_date?: string | null;
  parent_hu_id?: number | null;
  state?: string;
}

export async function loadPicker(
  token: string | null,
  kind: PickerKind,
  options: { search?: string; warehouseId?: number | null; ownerId?: number | null; limit?: number;
    offset?: number; objectId?: number; scan?: string } = {},
): Promise<PickerRow[]> {
  const envelope = await invokeRead<{ kind: string; rows: PickerRow[] }>(token, 'CAP-WEB-008', {
    kind, scan: options.scan,
    search: options.search || undefined,
    warehouse_id: options.warehouseId ?? undefined,
    owner_id: options.ownerId ?? undefined,
    limit: options.limit ?? 20,
    offset: options.offset,
    object_id: options.objectId,
  });
  return envelope.result.rows;
}

// ------------------------------------------------------------------ reports
export type ReportKind =
  | 'balance' | 'ledger' | 'documents' | 'tasks' | 'commands' | 'approvals' | 'quality';

export interface ReportEnvelope {
  kind: string;
  total?: number;
  offset?: number;
  limit?: number;
  rows?: Record<string, unknown>[];
  orders?: unknown;
  receipts?: unknown;
  outbound?: unknown;
  range_on_hand_by_uom?: QtyByUom[] | null;
}

export async function loadReport(
  token: string | null, kind: ReportKind, filters: Filters,
): Promise<ReportEnvelope> {
  const envelope = await invokeRead<ReportEnvelope>(token, 'CAP-WEB-009', clean({ ...filters, kind }));
  return envelope.result;
}

export function describeQty(rows: QtyByUom[] | undefined | null): string {
  if (!rows || rows.length === 0) return '—';
  return rows.map((row) => `${row.qty} ${row.uom}`).join(' · ');
}
