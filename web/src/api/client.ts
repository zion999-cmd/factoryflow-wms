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
  const { data } = await request<{ capabilities: CapabilityDescriptor[]; total: number }>(
    '/v1/capabilities?limit=200',
    { token },
  );
  return data.capabilities;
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
): Promise<{ approval_id: string; status: string }> {
  const { data } = await request<{ approval_id: string; status: string }>(
    `/v1/approvals/${approvalId}/decide`,
    { method: 'POST', body: { approve, note }, token },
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

export async function listSessions(
  token: string | null,
): Promise<{ sessions: { session_id: string; principal: string; created_at?: string }[] }> {
  const { data } = await request<{ sessions: { session_id: string; principal: string }[] }>(
    '/v1/admin/sessions',
    { token },
  );
  return data;
}

export async function revokeSession(token: string | null, sessionId: string): Promise<void> {
  await request(`/v1/admin/sessions/${sessionId}`, { method: 'DELETE', token });
}
