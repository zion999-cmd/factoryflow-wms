/**
 * Session state for the web console.
 *
 * The token lives in memory for the tab and is mirrored to sessionStorage so a reload keeps
 * the session; it is never written to localStorage (shared across tabs and永不过期) and never
 * to source code. The server remains the only source of truth for permissions and scope.
 */
import { whoami } from '../api/client';
import type { SessionInfo } from '../api/types';

const TOKEN_KEY = 'ffwms.token';
let token: string | null = null;

export function getToken(): string | null {
  if (token) return token;
  try {
    token = sessionStorage.getItem(TOKEN_KEY);
  } catch {
    token = null;
  }
  return token;
}

export function setToken(value: string | null): void {
  token = value;
  try {
    if (value) sessionStorage.setItem(TOKEN_KEY, value);
    else sessionStorage.removeItem(TOKEN_KEY);
  } catch {
    /* ignore storage failure: the in-memory token still works */
  }
}

export async function loadSession(): Promise<SessionInfo | null> {
  const current = getToken();
  if (!current) return null;
  try {
    return await whoami(current);
  } catch {
    setToken(null);
    return null;
  }
}
