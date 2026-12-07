import { useCallback, useEffect, useState } from 'react';
import { callCapability } from './client';
import { describeError } from './errors';
import { useSession } from '../app/session-context';

/** Small read helper: run a capability, keep its result and its failure separately. */
export function useCapability<T>(
  capabilityId: string,
  payload: Record<string, unknown> | null,
  extract?: (result: unknown) => T,
) {
  const { token } = useSession();
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const reload = useCallback(async () => {
    if (!token || payload === null) {
      setData(null);
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const response = await callCapability(token, capabilityId, payload);
      const value = extract ? extract(response.result) : (response.result as T);
      setData(value);
    } catch (cause) {
      setError(describeError(cause));
      setData(null);
    } finally {
      setLoading(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [token, capabilityId, JSON.stringify(payload)]);

  useEffect(() => {
    void reload();
  }, [reload]);

  return { data, error, loading, reload };
}
