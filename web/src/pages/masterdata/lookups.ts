import { useCallback, useEffect, useState } from 'react';
import type { CapabilityDescriptor } from '../../api/client';
import { invokeRead } from '../../api/commands';
import { useSession } from '../../app/session-context';

export interface Option {
  value: number;
  label: string;
  code: string;
}

interface StructureRow {
  id: number;
  code: string;
  name?: string;
}

/** Reference data the master-data forms need; loaded from the same capabilities as the tables. */
export function useLookups(enabled: boolean, refreshKey = 0) {
  const { token, scope } = useSession();
  const [warehouses, setWarehouses] = useState<Option[]>([]);
  const [owners, setOwners] = useState<Option[]>([]);
  const [uoms, setUoms] = useState<Option[]>([]);
  const [sites, setSites] = useState<Option[]>([]);
  const [zones, setZones] = useState<Option[]>([]);
  const [locations, setLocations] = useState<Option[]>([]);
  const [products, setProducts] = useState<Option[]>([]);

  const loadStructure = useCallback(
    async (entity: 'site' | 'warehouse' | 'zone' | 'location' | 'owner' | 'uom') => {
      if (!token) return [] as Option[];
      const response = await invokeRead<{ rows: StructureRow[] }>(token, 'CAP-MD-012', {
        action: 'list',
        entity,
      });
      const rows = response.result.rows ?? [];
      return rows.map((row) => ({
        value: row.id,
        code: row.code,
        label: row.name ? `${row.code} · ${row.name}` : row.code,
      }));
    },
    [token],
  );

  useEffect(() => {
    if (!enabled || !token) return;
    void (async () => {
      const [siteRows, warehouseRows, zoneRows, locationRows, ownerRows, uomRows] =
        await Promise.all([
          loadStructure('site'),
          loadStructure('warehouse'),
          loadStructure('zone'),
          loadStructure('location'),
          loadStructure('owner'),
          loadStructure('uom'),
        ]);
      setSites(siteRows);
      setWarehouses(warehouseRows);
      setZones(zoneRows);
      setLocations(locationRows);
      setOwners(ownerRows);
      setUoms(uomRows);
      try {
        const response = await invokeRead<{ products: { id: number; sku: string; name: string }[] }>(
          token, 'CAP-MD-013', { action: 'list' });
        setProducts((response.result.products ?? []).map((row) => ({
          value: row.id, code: row.sku, label: `${row.sku} · ${row.name}`,
        })));
      } catch {
        setProducts([]);
      }
    })();
  }, [enabled, token, loadStructure, scope.warehouseId, refreshKey]);

  return { warehouses, owners, uoms, sites, zones, locations, products };
}

/** Capability discovery is the runtime source of truth for "what can this principal call". */
export function useDiscovery() {
  const { token } = useSession();
  const [capabilities, setCapabilities] = useState<CapabilityDescriptor[]>([]);
  useEffect(() => {
    if (!token) return;
    void import('../../api/client').then(async ({ discoverCapabilities }) => {
      try {
        setCapabilities(await discoverCapabilities(token));
      } catch {
        setCapabilities([]);
      }
    });
  }, [token]);
  return capabilities;
}
