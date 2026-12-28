import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from 'react';
import { Button, Result } from 'antd';
import { ApiError } from '../api/errors';
import { login as apiLogin, logout as apiLogout, whoami } from '../api/client';
import type { ScopeOwner, ScopeWarehouse, SessionInfo } from '../api/types';
import { getToken, setToken } from '../auth/session';
import { can, canAll, canAny } from '../auth/permissions';

export interface ActiveScope {
  warehouseId: number | null;
  ownerId: number | null;
}

interface SessionContextValue {
  session: SessionInfo | null;
  token: string | null;
  loading: boolean;
  /** true while the stored token is being re-verified on first paint */
  restoring: boolean;
  signIn: (code: string, password: string) => Promise<void>;
  signOut: () => Promise<void>;
  reload: () => Promise<void>;
  warehouses: ScopeWarehouse[];
  owners: ScopeOwner[];
  scope: ActiveScope;
  setScope: (next: ActiveScope) => void;
  /** increments on every scope switch; pages use it to drop stale responses */
  scopeGeneration: number;
  can: (permission: string) => boolean;
  canAny: (permissions: string[]) => boolean;
  canAll: (permissions: string[]) => boolean;
}

const SessionContext = createContext<SessionContextValue | null>(null);

export function SessionProvider({ children }: { children: ReactNode }) {
  const [session, setSession] = useState<SessionInfo | null>(null);
  const [token, setTokenState] = useState<string | null>(getToken());
  const [loading, setLoading] = useState(false);
  const [uncertain, setUncertain] = useState(false);
  const [restoring, setRestoring] = useState<boolean>(getToken() !== null);
  const [scope, setScopeState] = useState<ActiveScope>({ warehouseId: null, ownerId: null });
  const [scopeGeneration, setScopeGeneration] = useState(0);

  const setScope = useCallback((next: ActiveScope) => {
    setScopeState(next);
    // A response that arrives after the switch describes the old scope and must not paint.
    setScopeGeneration((value) => value + 1);
  }, []);

  const applySession = useCallback((info: SessionInfo | null) => {
    setSession(info);
    if (!info) {
      setScopeState({ warehouseId: null, ownerId: null });
      return;
    }
    // Default the scope to the first authorised warehouse/owner; the switch is a *filter*
    // over the server scope, never a widening of it.
    setScopeState((current) => ({
      warehouseId:
        current.warehouseId && info.warehouse_ids.includes(current.warehouseId)
          ? current.warehouseId
          : info.warehouses[0]?.id ?? null,
      // Default to *all* authorised owners: picking the first one silently hides the rest
      // of the warehouse's stock, which is worse than showing everything the user may see.
      ownerId:
        current.ownerId && info.owner_ids.includes(current.ownerId) ? current.ownerId : null,
    }));
  }, []);

  // A reload must not trust what the browser stored: re-verify the token with the server
  // and rebuild the scope from its answer.
  useEffect(() => {
    let cancelled = false;
    void (async () => {
      const current = getToken();
      if (!current) {
        setRestoring(false);
        return;
      }
      try {
        const info = await whoami(current);
        if (!cancelled && getToken() === current) applySession(info);
      } catch (error) {
        // Navigation can abort /auth/me. Render no business UI until the server confirms.
        if (cancelled || getToken() !== current) return;
        if (error instanceof ApiError && [401,403].includes(error.status)) {
          setToken(null);
          setTokenState(null);
        } else {
          setUncertain(true);
        }
      } finally {
        if (!cancelled) setRestoring(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [applySession]);

  const signIn = useCallback(
    async (code: string, password: string) => {
      setLoading(true);
      try {
        const result = await apiLogin(code, password);
        setToken(result.access_token);
        setTokenState(result.access_token);
        const info = await whoami(result.access_token);
        applySession(info);
      } finally {
        setLoading(false);
      }
    },
    [applySession],
  );

  const signOut = useCallback(async () => {
    try {
      if (getToken()) await apiLogout(getToken());
    } catch {
      /* a failed logout still clears the local session */
    }
    setToken(null);
    setTokenState(null);
    applySession(null);
  }, [applySession]);

  // Any 401 from the API means the verified session is gone: the shell must return to the
  // login screen instead of leaving half-loaded pages behind.
  useEffect(() => {
    const handler = () => {
      setToken(null);
      setTokenState(null);
      applySession(null);
    };
    window.addEventListener('ffwms:session-expired', handler);
    return () => window.removeEventListener('ffwms:session-expired', handler);
  }, [applySession]);

  const reload = useCallback(async () => {
    const current = getToken();
    if (!current) return;
    const info = await whoami(current);
    if (getToken() === current) applySession(info);
  }, [applySession]);

  const value = useMemo<SessionContextValue>(() => {
    const permissions = session?.permissions ?? [];
    return {
      session,
      token,
      loading,
      restoring,
      signIn,
      signOut,
      reload,
      warehouses: session?.warehouses ?? [],
      owners: session?.owners ?? [],
      scope,
      scopeGeneration,
      setScope,
      can: (permission) => can(permissions, permission),
      canAny: (required) => canAny(permissions, required),
      canAll: (required) => canAll(permissions, required),
    };
  }, [session, token, loading, restoring, signIn, signOut, reload, scope, scopeGeneration,
      setScope]);

  if (uncertain && token) return <Result status="warning" title="暂时无法核实登录状态"
    subTitle="请检查连接，重新核实后再办理业务。"
    extra={[<Button key="retry" type="primary" onClick={() => window.location.reload()}>重新核实</Button>,
      <Button key="exit" onClick={() => { void signOut().then(() => setUncertain(false)); }}>退出本次登录</Button>]}/>;
  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>;
}

export function useSession(): SessionContextValue {
  const value = useContext(SessionContext);
  if (!value) throw new Error('useSession must be used inside SessionProvider');
  return value;
}

export function useSessionBootstrap(): { ready: boolean } {
  const [ready] = useState(true);
  return { ready };
}
