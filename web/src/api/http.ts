/**
 * The only way the web product talks to the server.
 *
 * Rules encoded here (P0006.1 §6):
 * - the bearer token comes from the session store, never from a component;
 * - a network failure is reported as *unknown outcome*, not as a business failure;
 * - the response body is parsed once and typed by the caller.
 */
import { getToken } from '../auth/session';
import { ApiError, classifyStatus } from './errors';

export interface HttpOptions {
  method?: 'GET' | 'POST' | 'PUT' | 'DELETE';
  body?: unknown;
  token?: string | null;
  signal?: AbortSignal;
}

export interface HttpResult<T> {
  status: number;
  data: T;
}

const BASE = ''; // same origin: FastAPI serves the API and the static app

interface ErrorBody {
  /** the API uses both shapes: `{"error": {...}}` and `{"error": "code", "message": ...}` */
  error?: string | { code?: string; message?: string; trace_id?: string; details?: unknown };
  message?: string;
  detail?: unknown;
  details?: unknown;
}

function parseBody(text: string): ErrorBody {
  try {
    return JSON.parse(text) as ErrorBody;
  } catch {
    return {};
  }
}

/** The most specific sentence the server gave us, without inventing one. */
function describeBody(body: ErrorBody, status: number): string {
  const error = body.error;
  const parts: string[] = [];
  if (typeof error === 'string') parts.push(error);
  else if (error?.code) parts.push(error.code);
  const message = (typeof error === 'object' ? error?.message : undefined) ?? body.message;
  if (message) parts.push(message);
  const detail = typeof body.detail === 'string' ? body.detail : undefined;
  if (detail) parts.push(detail);
  const details = (typeof error === 'object' ? error?.details : undefined) ?? body.details;
  const reason = (details as { reason?: unknown } | undefined)?.reason;
  if (typeof reason === 'string') parts.push(`原因：${reason}`);
  // A schema validation failure lists the offending paths; show the first few, bounded.
  const issues = Array.isArray(details) ? details as { message?: string; path?: unknown }[] : [];
  for (const issue of issues.slice(0, 3)) {
    const path = Array.isArray(issue.path) ? issue.path.join('.') : '';
    parts.push(`${path}${path ? ': ' : ''}${issue.message ?? ''}`.trim());
  }
  const text = parts.filter(Boolean).join(' · ');
  return text || `请求失败（${status}）`;
}

export async function request<T>(path: string, options: HttpOptions = {}): Promise<HttpResult<T>> {
  const headers: Record<string, string> = { Accept: 'application/json' };
  if (options.body !== undefined) headers['Content-Type'] = 'application/json';
  headers['X-FFWMS-Client'] = window.location.pathname.startsWith('/app/pda') ? 'pda' : 'web';
  if (options.token) headers.Authorization = `Bearer ${options.token}`;

  let response: Response;
  try {
    response = await fetch(`${BASE}${path}`, {
      method: options.method ?? 'GET',
      headers,
      body: options.body === undefined ? undefined : JSON.stringify(options.body),
      signal: options.signal,
      credentials: 'same-origin',
    });
  } catch {
    // Timeout, DNS, offline: the server may still have executed the command. The caller
    // must look the command up instead of assuming failure.
    throw new ApiError('网络请求失败', { kind: 'network', status: 0, retryable: true });
  }

  const text = await response.text();
  if (response.status === 401 && options.token && options.token === getToken()) {
    // The verified session is gone; the shell listens for this and returns to login.
    window.dispatchEvent(new Event('ffwms:session-expired'));
  }
  if (!response.ok) {
    const payload = parseBody(text);
    const error = payload.error;
    throw new ApiError(describeBody(payload, response.status), {
      kind: classifyStatus(response.status),
      status: response.status,
      code: typeof error === 'string' ? error : error?.code,
      traceId: typeof error === 'object' ? error?.trace_id : undefined,
      retryable: typeof error === 'object'
        ? (error as { retryable?: boolean } | undefined)?.retryable : undefined,
      details: (typeof error === 'object' ? error?.details : undefined) ?? payload.details,
    });
  }
  return { status: response.status, data: (text ? JSON.parse(text) : {}) as T };
}

/** Same-origin authenticated stream. End of transport never implies completion. */
export async function readProgress<T>(path:string, token:string, signal:AbortSignal, onRow:(item:T)=>void) {
  const response = await fetch(path, {signal,credentials:'same-origin',
    headers:{Authorization:'Bearer '+token, Accept:'application/x-ndjson'}});
  if (!response.ok || !response.body) throw new Error('无法读取进度，请检查登录状态。');
  let buffer = '';
  const reader = response.body.pipeThrough(new window.TextDecoderStream()).getReader();
  try {
    for (;;) {
      const {done,value} = await reader.read();
      if (done) { if (buffer) throw new Error('进度传输中断。'); return; }
      const parts = (buffer + value).split('\n');
      buffer = parts.pop() ?? '';
      for (const line of parts) {
        const item = JSON.parse(line);
        if (item.reauth) throw new Error('会话或授权已变化，请重新登录。');
        onRow(item);
      }
    }
  } finally { await reader.cancel(); }
}
