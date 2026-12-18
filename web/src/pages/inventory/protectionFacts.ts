export interface Hold {
  hold_id: number; location_id: number; identity_id: number; owner: string; warehouse: string;
  location: string; sku: string; lot?: string; serial?: string; hu?: string; source: string;
  reason?: string; state: 'open' | 'released'; qty: string; released: string; remaining: string;
  uom: string; responsible: string; created_at: string; released_at?: string;
  incident_id?: number; reference?: string;
}

export function releaseBody(row: Pick<Hold, 'hold_id' | 'identity_id' | 'location_id' | 'remaining'>, qty: string) {
  const { hold_id, identity_id, location_id, remaining } = row;
  return { action: 'release', hold_id, qty, expected: { identity_id, location_id, remaining } };
}
