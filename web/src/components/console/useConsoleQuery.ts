/**
 * One paging/filtering loop for every console screen (P0006.3 §4.1).
 *
 * The rules it enforces, once, instead of in ten pages:
 *
 * - **the server pages.** `total` comes from the server's filtered range, so a page never claims
 *   to be the whole result set;
 * - **a scope switch invalidates in-flight reads.** A response that arrives after the warehouse
 *   was changed describes the old scope and must not paint (P0006.1 §5);
 * - **writes refresh reads.** After a settled submission the shell dispatches `ffwms:reload` and
 *   the workbench re-reads the documents instead of trusting its own optimistic copy.
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { useSession } from '../../app/session-context';
import { describeError } from '../../api/errors';

export interface ConsoleQuery<T> {
  rows: T;
  total: number;
  loading: boolean;
  error: string | null;
  reload: () => Promise<void>;
  page: number;
  pageSize: number;
  setPage: (page: number) => void;
  setPageSize: (size: number) => void;
  applied: Record<string, unknown>;
  apply: (filters: Record<string, unknown>) => void;
}

export function useConsoleQuery<T>(
  loader: (token: string | null, filters: Record<string, unknown>) => Promise<T>,
  options: {
    initial?: Record<string, unknown>;
    pageSize?: number;
    /** row count of a page result, when the loader returns a wrapper instead of a page */
    totalOf?: (value: T) => number;
  } = {},
): ConsoleQuery<T> {
  const { token, scope, scopeGeneration } = useSession();
  const [applied, setApplied] = useState<Record<string, unknown>>(options.initial ?? {});
  const [page, setPage] = useState(0);
  const [pageSize, setPageSize] = useState(options.pageSize ?? 25);
  const [data, setData] = useState<T | null>(null);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const sequence = useRef(0);

  // The scope is a *filter over the server scope*: change it and the query is re-run.
  const scopeFilters = {
    ...(scope.warehouseId ? { warehouse_id: scope.warehouseId } : {}),
  };

  const run = useCallback(async () => {
    if (!token) {
      setData(null);
      setTotal(0);
      return;
    }
    const current = ++sequence.current;
    setLoading(true);
    setError(null);
    try {
      const value = await loader(token, {
        ...applied, ...scopeFilters, offset: page * pageSize, limit: pageSize,
      });
      if (current !== sequence.current) return; // stale scope or superseded filter
      setData(value);
      const rows = value as unknown as { total?: number; rows?: unknown[] };
      setTotal(options.totalOf ? options.totalOf(value) : (rows.total ?? rows.rows?.length ?? 0));
    } catch (cause) {
      if (current !== sequence.current) return;
      setError(describeError(cause));
      setData(null);
      setTotal(0);
    } finally {
      if (current === sequence.current) setLoading(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [token, JSON.stringify(applied), page, pageSize, scope.warehouseId, scopeGeneration]);

  useEffect(() => {
    void run();
  }, [run]);

  useEffect(() => {
    const handler = () => void run();
    window.addEventListener('ffwms:reload', handler);
    return () => window.removeEventListener('ffwms:reload', handler);
  }, [run]);

  const apply = useCallback((filters: Record<string, unknown>) => {
    setApplied(filters);
    setPage(0);
  }, []);

  return {
    rows: (data ?? ([] as unknown as T)),
    total,
    loading,
    error,
    reload: run,
    page,
    pageSize,
    setPage,
    setPageSize: (size) => {
      setPageSize(size);
      setPage(0);
    },
    applied,
    apply,
  };
}
