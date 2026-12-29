/**
 * A single-object capability read (P0006.3 §4).
 *
 * The console pages mostly use paged console reads, but a detail panel sometimes needs exactly one
 * authoritative object (`CAP-IN-009` variances, `CAP-PA-006` placement state…). This hook keeps
 * that honest: reads never register a pending command, a failure is a failure (not an empty
 * result), and a scope switch drops the in-flight answer.
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { invokeRead } from '../../api/commands';
import { describeError } from '../../api/errors';
import { useSession } from '../../app/session-context';

export function useCapabilityRead<T>(
  capabilityId: string,
  payload: Record<string, unknown> | null,
  extract?: (result: unknown) => T,
  refreshKey?: number,
) {
  const { token, scopeGeneration } = useSession();
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const sequence = useRef(0);

  const reload = useCallback(async () => {
    const current = ++sequence.current;
    if (!token || payload === null) {
      setLoading(false);
      setError(null);
      setData(null);
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const envelope = await invokeRead<unknown>(token, capabilityId, payload);
      if (current !== sequence.current) return;
      setData(extract ? extract(envelope.result) : (envelope.result as T));
    } catch (cause) {
      if (current !== sequence.current) return;
      setError(describeError(cause));
      setData(null);
    } finally {
      if (current === sequence.current) setLoading(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [token, capabilityId, JSON.stringify(payload), scopeGeneration, refreshKey]);

  useEffect(() => {
    const epoch=sequence;
    void reload();
    return () => { epoch.current++; };
  }, [reload]);

  return { data, error, loading, reload };
}
