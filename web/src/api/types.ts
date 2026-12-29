/** Shapes the console relies on. They mirror the server payloads, not a local model. */
export interface ScopeWarehouse {
  id: number;
  code: string;
  name: string;
}
export interface ScopeOwner {
  id: number;
  code: string;
  name: string;
}
export interface SessionInfo {
  principal_id: string;
  principal_type: string;
  session_id: string;
  permissions: string[];
  global_scope: boolean;
  warehouse_ids: number[];
  owner_ids: number[];
  warehouses: ScopeWarehouse[];
  owners: ScopeOwner[];
  delegated_by?: string | null;
}

export interface LoginResult {
  access_token: string;
  principal: string;
  session_id: string;
  expires_at?: string;
}

export interface CapabilityEnvelope<T = unknown> {
  capability_id: string;
  status: string;
  result: T;
  command_ref: string | null;
  request_id: string | null;
  approval_consumed: boolean;
  contract: string;
  replayed?: boolean;
}

export interface CommandLookup {
  command_ref: string;
  capability_id: string;
  status: string;
  result: unknown;
  replayed?: boolean;
}

export interface ApprovalSummary {
  flow_step?:Pick<ApprovalFlow,'title'|'revision'|'state'|'overdue'|'pending'>;
  approval_id: string;
  capability_id: string;
  status: string;
  requested_by: string;
  decided_by?: string | null;
  requested_at?: string | null;
  decided_at?: string | null;
  warehouse_id?: number | null;
  owner_id?: number | null;
  executable?: boolean;
  subject?: Record<string, unknown>;
  task_review?: { task_no?: string | null; action?: string | null; warehouses: string[]; covered: boolean;
    restore_location?: string | null; restore_qty?: string | null; quantities: { qty: string; uom: string }[] };
}

export interface ApprovalFlow {
  target?:string; ready?:boolean;
  version: number; revision: number; title: string; state: string; kind: string;
  join?: string; overdue: boolean; due_at?: string | null;
  pending: { index: number; role: string; backup?:string | null; person?: string | null }[];
  history: { title: string; actor: string; action: string; at: string; note?: string | null }[];
}

interface StrategyState {
  enabled: boolean; version: number | null; sku?: string; weights?: Record<string,number>;
  putaway_zone?: {code:string} | null; pick_zone?: {code:string} | null;
}
export interface StrategyImpact {
  warehouse:string; owner:string; action:string; rule_version:number;
  before:StrategyState; after:StrategyState;
}

export interface ApprovalDetail extends ApprovalSummary {
  strategy_impact?: StrategyImpact;
  flow?: ApprovalFlow;
  scope_digest: string;
  expires_at?: string | null;
  consumed_at?: string | null;
  consumed_by?: string | null;
  approved_for?: string | null;
  decision_note?: string | null;
  subject?: Record<string, unknown>;
}

export interface Page<T> {
  count: number;
  total: number;
  limit: number;
  offset: number;
  rows?: T[];
  [key: string]: unknown;
}
