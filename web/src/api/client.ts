/** Typed helpers over the unified capability endpoint. */
import { invoke, type InvokeOptions, type InvokeResult } from './commands';
import { request } from './http';
import type {
  ApprovalDetail,
  ApprovalSummary,
  SessionInfo,
  LoginResult,
} from './types';

export type { InvokeOptions, InvokeResult };

export interface CapabilityDescriptor {
  capability_id: string;
  name: string;
  permissions: string[];
  side_effect_level: string;
  documentation_ref?: string;
}

/** What this principal may actually reach (permission + admission), per the server. */
export async function discoverCapabilities(token: string | null): Promise<CapabilityDescriptor[]> {
  const items: CapabilityDescriptor[] = [];
  const known = new Set<string>();
  let total: number | undefined;
  for (;;) {
    const suffix = items.length ? '&offset=' + items.length : '';
    const { data } = await request<{ capabilities: CapabilityDescriptor[]; total: number }>(
      '/v1/capabilities?limit=200' + suffix, { token });
    total ??= data.total;
    if (!Number.isSafeInteger(total) || total < 0 || data.total !== total ||
        (!data.capabilities.length && items.length < total) || items.length + data.capabilities.length > total) {
      throw new Error('可用操作目录已变化或返回不完整，请刷新。');
    }
    for (const item of data.capabilities) {
      if (known.has(item.capability_id)) throw new Error('可用操作目录重复，请刷新。');
      known.add(item.capability_id);
      items.push(item);
    }
    if (items.length === total) return items;
  }
}

export function callCapability<T = unknown>(
  token: string | null,
  capabilityId: string,
  payload: Record<string, unknown>,
  options: InvokeOptions = {},
): Promise<InvokeResult<T>> {
  return invoke<T>(token, capabilityId, payload, options);
}

export async function login(code: string, password: string): Promise<LoginResult> {
  const { data } = await request<LoginResult>('/v1/auth/login', {
    method: 'POST',
    body: { code, password },
  });
  return data;
}

export async function logout(token: string | null): Promise<void> {
  await request('/v1/auth/logout', { method: 'POST', token });
}

export async function whoami(token: string | null): Promise<SessionInfo> {
  const { data } = await request<SessionInfo>('/v1/auth/me', { token });
  return data;
}

export async function changePassword(
  token: string | null,
  currentPassword: string,
  newPassword: string,
): Promise<void> {
  await request('/v1/auth/password', {
    method: 'POST',
    body: { current_password: currentPassword, new_password: newPassword },
    token,
  });
}

export interface ApprovalListQuery {
  status?: string;
  capability_id?: string;
  view?: 'all' | 'mine' | 'pending';
  limit?: number;
  offset?: number;
}

export async function listApprovals(
  token: string | null,
  query: ApprovalListQuery = {},
): Promise<{ approvals: ApprovalSummary[]; total: number }> {
  const params = new URLSearchParams();
  if (query.status) params.set('status', query.status);
  if (query.capability_id) params.set('capability_id', query.capability_id);
  if (query.view) params.set('view', query.view);
  params.set('limit', String(query.limit ?? 50));
  params.set('offset', String(query.offset ?? 0));
  const { data } = await request<{ approvals: ApprovalSummary[]; total: number }>(
    `/v1/approvals?${params.toString()}`,
    { token },
  );
  return data;
}

export async function getApproval(token: string | null, approvalId: string): Promise<ApprovalDetail> {
  const { data } = await request<ApprovalDetail>(`/v1/approvals/${approvalId}`, { token });
  return data;
}

export async function requestApproval(
  token: string | null,
  capabilityId: string,
  payload: Record<string, unknown>,
): Promise<{ approval_id: string; status: string }> {
  const { data } = await request<{ approval_id: string; status: string }>('/v1/approvals', {
    method: 'POST',
    body: { capability_id: capabilityId, payload },
    token,
  });
  return data;
}

export async function decideApproval(
  token: string | null,
  approvalId: string,
  approve: boolean,
  note?: string,
  flow_version?: number, send_back = false,
): Promise<{ approval_id: string; status: string }> {
  const { data } = await request<{ approval_id: string; status: string }>(
    `/v1/approvals/${approvalId}/decide`,
    { method: 'POST', body: { approve, note, flow_version, send_back }, token },
  );
  return data;
}

export async function revokeApproval(token: string | null, approvalId: string): Promise<void> {
  await request(`/v1/approvals/${approvalId}/revoke`, { method: 'POST', token });
}

export interface PrincipalRow {
  code: string;
  kind: string;
  display_name?: string;
  status: string;
  roles?: string[];
  warehouse_ids?: number[];
  owner_ids?: number[];
  permissions?: string[];
}

export async function listPrincipals(token: string | null): Promise<PrincipalRow[]> {
  const { data } = await request<{ principals: PrincipalRow[]; total: number }>(
    '/v1/admin/principals?limit=200',
    { token },
  );
  return data.principals;
}

export async function createPrincipal(
  token: string | null,
  body: { code: string; kind: string; password?: string; display_name?: string },
): Promise<PrincipalRow> {
  const { data } = await request<{ principal: PrincipalRow }>('/v1/admin/principals', {
    method: 'POST',
    body,
    token,
  });
  return data.principal;
}

export async function setPrincipalStatus(
  token: string | null,
  code: string,
  status: string,
): Promise<void> {
  await request(`/v1/admin/principals/${code}/status`, {
    method: 'POST',
    body: { status },
    token,
  });
}

export async function setPrincipalScopes(
  token: string | null,
  code: string,
  warehouseIds: number[],
  ownerIds: number[],
): Promise<void> {
  await request(`/v1/admin/principals/${code}/scopes`, {
    method: 'POST',
    body: { warehouse_ids: warehouseIds, owner_ids: ownerIds },
    token,
  });
}

export async function grantRole(
  token: string | null,
  code: string,
  roleCode: string,
): Promise<void> {
  await request(`/v1/admin/principals/${code}/roles`, {
    method: 'POST',
    body: { role_code: roleCode },
    token,
  });
}

export interface PrincipalDetail extends PrincipalRow {
  effective: {
    permissions: string[]; origins: Record<string, string[]>; restriction: string;
    warehouse_ids: number[]; owner_ids: number[]; delegator: string | null;
  };
  roles: string[];
  permissions: string[];
  locked_until?: string | null;
  delegator_code?: string | null;
}

export async function getPrincipal(
  token: string | null,
  code: string,
): Promise<PrincipalDetail> {
  const { data } = await request<PrincipalDetail>(`/v1/admin/principals/${code}`, { token });
  return data;
}

export async function listSessions(
  token: string | null,
): Promise<{ sessions: { session_id: string; principal: string; created_at?: string }[] }> {
  const { data } = await request<{ sessions: { session_id: string; principal: string }[] }>(
    '/v1/admin/sessions',
    { token },
  );
  return data;
}

export interface RoleRow {
  code: string;
  name: string;
  is_admin: boolean;
  active: boolean;
  /** Bumped on every permission change; an edit must present the version it saw. */
  version: number;
  permissions: string[];
  principal_count: number;
}

export interface RoleDirectory {
  permissions: PermissionCatalogRow[];
  templates: Array<{code:string; name:string; description:string; permissions:string[]}>;
  actions: Array<{
    key:string; name:string; action:string|null; required:string[];
    extra:Record<string,string[]>; scope:string; approval:string[]; actor:string;
    entries:string[]; effect:string; ai:'human'|'approval'|'proposal'|'query';
  }>;
}

export interface PermissionCatalogRow {
  name: string;
  review: boolean;
  code: string;
  area: string;
  description: string;
}

export async function listRoles(token: string | null): Promise<RoleRow[]> {
  const { data } = await request<{ roles: RoleRow[] }>('/v1/admin/roles', { token });
  return data.roles;
}

/**
 * Replace a role's permissions (PUT). A role edit must be able to *remove* a permission, so it
 * cannot reuse the create endpoint, and it carries the version the screen displayed.
 */
export async function updateRole(
  token: string | null,
  code: string,
  permissions: string[],
  expectedVersion: number,
  name?: string,
): Promise<void> {
  await request(`/v1/admin/roles/${encodeURIComponent(code)}`, {
    method: 'PUT',
    body: { permissions, expected_version: expectedVersion, name },
    token,
  });
}

export async function setRoleState(
  token: string | null,
  code: string,
  active: boolean,
  expectedVersion: number,
): Promise<void> {
  await request(`/v1/admin/roles/${encodeURIComponent(code)}/state`, {
    method: 'POST',
    body: { active, expected_version: expectedVersion },
    token,
  });
}

/** What disabling a role would do, before anyone confirms it (server computes the facts). */
export interface RoleImpact {
  assigned:{warehouses:number; owners:number};
  history: Array<{at:string; actor:string; action:string; version:number|null;
    permissions:string[]|null; name:string|null}>;
  code: string;
  name: string;
  version: number;
  active: boolean;
  principal_count: number;
  active_principal_count: number;
  principals: { code: string; status: string }[];
  permissions: string[];
  carries_admin: boolean;
  blocked: boolean;
  reason: string | null;
}

export async function roleImpact(token: string | null, code: string): Promise<RoleImpact> {
  const { data } = await request<RoleImpact>(
    `/v1/admin/roles/${encodeURIComponent(code)}/impact`, { token });
  return data;
}

export async function roleDirectory(token: string | null): Promise<RoleDirectory> {
  const { data } = await request<RoleDirectory>('/v1/admin/permissions', { token });
  return data;
}

export async function createCustomRole(token: string, code: string, name: string, permissions: string[]) {
  await request('/v1/admin/roles', {method:'POST',token,body:{code,name,permissions}});
}

export async function revokeRole(
  token: string | null,
  principalCode: string,
  roleCode: string,
): Promise<void> {
  await request(`/v1/admin/principals/${principalCode}/roles/${roleCode}`, {
    method: 'DELETE',
    token,
  });
}

export async function createServicePrincipal(
  token: string | null,
  body: { code: string; kind: string; display_name?: string },
): Promise<{ code: string; kind: string; secret: string }> {
  const { data } = await request<{ code: string; kind: string; secret: string }>(
    '/v1/admin/service-principals',
    { method: 'POST', body, token },
  );
  return data;
}

export async function rotateCredential(
  token: string | null,
  code: string,
): Promise<{ secret: string }> {
  const { data } = await request<{ secret: string }>(
    `/v1/admin/principals/${code}/rotate`,
    { method: 'POST', token },
  );
  return data;
}

export interface DelegationRow {
  agent_code: string;
  delegator_code: string;
  purpose?: string;
  status: string;
  valid_until?: string | null;
}

export async function listDelegations(token: string | null): Promise<DelegationRow[]> {
  const { data } = await request<{ delegations: DelegationRow[] }>(
    '/v1/admin/delegations',
    { token },
  );
  return data.delegations;
}

export async function createDelegation(
  token: string | null,
  body: { agent_code: string; delegator_code: string; purpose?: string },
): Promise<void> {
  await request('/v1/admin/delegations', { method: 'POST', body, token });
}

export async function revokeDelegation(
  token: string | null,
  agentCode: string,
  delegatorCode: string,
): Promise<void> {
  await request(
    `/v1/admin/delegations?agent_code=${encodeURIComponent(agentCode)}`
      + `&delegator_code=${encodeURIComponent(delegatorCode)}`,
    { method: 'DELETE', token },
  );
}

export async function revokeSession(token: string | null, sessionId: string): Promise<void> {
  await request(`/v1/admin/sessions/${sessionId}`, { method: 'DELETE', token });
}
