/**
 * Capability descriptions, cached per capability (P0006.3 §4.4).
 *
 * The console needs one fact from the contract that the *payload* cannot be guessed at: whether a
 * write takes its idempotency reference **inside the payload** (`command_ref`) as well as in the
 * envelope. Getting that wrong is not cosmetic - a retry with a freshly generated payload
 * reference would look like a different command to the server and could double-post.
 *
 * The description comes from the server (`/v1/capabilities/{id}`), which is already authorised for
 * this principal; nothing is hard-coded in the browser.
 */
import { useEffect, useState } from 'react';
import { request } from './http';
import { useSession } from '../app/session-context';

export interface CapabilityDescription {
  capability_id: string;
  name: string;
  side_effect_level: string;
  permissions: string[];
  approval_required: boolean;
  input_schema: {
    required?: string[];
    properties?: Record<string, unknown>;
    oneOf?: { properties?: Record<string, unknown> }[];
  };
  output_schema?: Record<string, unknown>;
}

const cache = new Map<string, CapabilityDescription>();

export async function describeCapability(
  token: string | null, capabilityId: string,
): Promise<CapabilityDescription | null> {
  if (!token) return null;
  const hit = cache.get(capabilityId);
  if (hit) return hit;
  try {
    const { data } = await request<CapabilityDescription>(
      `/v1/capabilities/${capabilityId}`, { token });
    cache.set(capabilityId, data);
    return data;
  } catch {
    // A capability the caller may not use does not exist for it; the caller decides what to do.
    return null;
  }
}

/** Does this write carry `command_ref` inside its payload? Read from the contract itself. */
export function commandRefInPayload(description: CapabilityDescription | null): boolean {
  const schema = description?.input_schema;
  if (schema?.properties) return Object.prototype.hasOwnProperty.call(schema.properties, 'command_ref');
  const branches = schema?.oneOf;
  return Array.isArray(branches) && branches.length > 0 &&
    branches.every(branch => branch?.properties && Object.prototype.hasOwnProperty.call(branch.properties, 'command_ref'));
}

export function requiresApproval(description: CapabilityDescription | null): boolean {
  return Boolean(description?.approval_required);
}

export function useCapabilityDescription(capabilityId: string) {
  const { token } = useSession();
  const [description, setDescription] = useState<CapabilityDescription | null>(
    cache.get(capabilityId) ?? null);
  useEffect(() => {
    let alive = true;
    void describeCapability(token, capabilityId).then((next) => {
      if (alive) setDescription(next);
    });
    return () => { alive = false; };
  }, [token, capabilityId]);
  return description;
}
