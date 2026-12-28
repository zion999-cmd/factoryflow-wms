import type { SessionInfo } from '../api/types';
import type { ActiveScope } from '../app/session-context';

const key = 'ffwms.selected-scope';
type Profile = Pick<SessionInfo,'session_id'|'principal_id'|'warehouses'|'owners'>;

export function rememberScope(profile: Profile | null, selection?: ActiveScope) {
  try {
    if (!profile || !selection) sessionStorage.removeItem(key);
    else sessionStorage.setItem(key, JSON.stringify({
      actor: profile.principal_id, session: profile.session_id, ...selection,
    }));
  } catch {
    // Private storage can be unavailable. The live filter remains usable.
  }
}

export function restoredScope(profile: Profile): ActiveScope {
  // The tab only suggests a selection. Even global accounts must resolve each
  // ID against the visible records in the current /auth/me response.
  const fallback = { warehouseId: profile.warehouses[0]?.id ?? null, ownerId: null };
  try {
    const hint = JSON.parse(sessionStorage.getItem(key) ?? 'null');
    if (!hint || !profile.session_id || hint.session !== profile.session_id ||
      hint.actor !== profile.principal_id) return fallback;
    return {
      warehouseId: profile.warehouses.find(w => w.id === hint.warehouseId)?.id ?? fallback.warehouseId,
      ownerId: profile.owners.find(o => o.id === hint.ownerId)?.id ?? null,
    };
  } catch {
    return fallback;
  }
}
