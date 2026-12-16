import type { ShipmentRow, StagedRow } from '../../api/console';

const extra = [['packing_code', '箱号'], ['hu_code', '载具编码'], ['lot_code', '批次'], ['serial_no', '序列号']] as const;
export function scanFields(row?: Partial<StagedRow>): ReadonlyArray<readonly [string, string]> {
  return [['sku', '物料编码'], ['qty', '实数'], ...extra.filter(([name]) => row?.[name] != null)];
}

export function dispatchControls(mode: 'direct' | 'checked',
  checks: Pick<ShipmentRow['checks'][number], 'revision' | 'action'>[]) {
  const previous = checks[checks.length - 1];
  const loaded = previous?.action === 'load';
  const action = mode === 'direct' ? null : loaded ? 'unload' : previous?.action === 'verify' ? 'load' : 'verify';
  return { action, canShip: mode === 'direct' || loaded, canCancel: !loaded,
    revision: previous?.revision ?? 0 } as const;
}
