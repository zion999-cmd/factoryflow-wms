/**
 * The only way the web product talks to the server.
 *
 * Rules encoded here (P0006.1 §6):
 * - the bearer token comes from the session store, never from a component;
 * - a network failure is reported as *unknown outcome*, not as a business failure;
 * - the response body is parsed once and typed by the caller.
 */
import { ApiError, classifyStatus } from './errors';

export interface HttpOptions {
  method?: 'GET' | 'POST' | 'DELETE';
  body?: unknown;
  token?: string | null;
  signal?: AbortSignal;
}

export interface HttpResult<T> {
  status: number;
  data: T;
}

const BASE = ''; // same origin: FastAPI serves the API and the static app

function parseBody(text: string): { error?: { code?: string; message?: string; trace_id?: string }; detail?: unknown } {
  try {
    return JSON.parse(text) as { error?: { code?: string; message?: string; trace_id?: string }; detail?: unknown };
  } catch {
    return {};
  }
}

export async function request<T>(path: string, options: HttpOptions = {}): Promise<HttpResult<T>> {
  const headers: Record<string, string> = { Accept: 'application/json' };
  if (options.body !== undefined) headers['Content-Type'] = 'application/json';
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
  if (response.status === 401) {
    // The verified session is gone; the shell listens for this and returns to login.
    window.dispatchEvent(new Event('ffwms:session-expired'));
  }
  if (!response.ok) {
    const payload = parseBody(text);
    const detail = typeof payload.detail === 'string' ? payload.detail : undefined;
    throw new ApiError(payload.error?.message ?? detail ?? `请求失败（${response.status}）`, {
      kind: classifyStatus(response.status),
      status: response.status,
      code: payload.error?.code,
      traceId: payload.error?.trace_id,
      retryable: (payload.error as { retryable?: boolean } | undefined)?.retryable,
    });
  }
  return { status: response.status, data: (text ? JSON.parse(text) : {}) as T };
}
