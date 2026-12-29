/**
 * Warehouse Designer API (P0006.2).
 *
 * The Designer is a product surface on the same capability API: reads go through `invokeRead`
 * (a failed read is not a business submission), writes go through the shared submission
 * lifecycle so a lost response cannot become a duplicate warehouse.
 */
import { invokeRead } from './commands';
import type { CapabilityEnvelope } from './types';

export interface DesignerLocation {
  id: number;
  code: string;
  name: string;
  kind: string;
  zone_id: number | null;
  aisle_id: number | null;
  rack_id: number | null;
  level_no: number | null;
  x_m: string | null;
  y_m: string | null;
  length_cm: string | null;
  width_cm: string | null;
  height_cm: string | null;
  capacity: string | null;
  capacity_uom: string | null;
  max_weight: string | null;
  max_volume_l: string | null;
  storage_mode: string;
  mixing: string;
  access: string;
  pick_sequence: number;
  location_type_id: number | null;
  barcode: string | null;
  active: boolean;
  stack: null | {
    id: number;
    code: string;
    max_layers: number;
    max_total_weight: string | null;
    allowed_hu_types: string[];
  };
}

export interface DesignerStructure {
  warehouse: { id: number; code: string; name: string };
  /** whole warehouse / current filter / this page - three distinct facts */
  warehouse_locations: number;
  filtered: number;
  loaded: number;
  has_more: boolean;
  layout: null | { version: number; note: string | null };
  zones: { id: number; code: string; name: string; kind: string;
           x_m: string | null; y_m: string | null; boundary: number[][] | null;
           active: boolean }[];
  aisles: { id: number; code: string; name: string; zone_id: number | null;
            active: boolean }[];
  racks: { id: number; code: string; aisle_id: number; levels: number | null;
           active: boolean }[];
  levels: number[];
  counts: { zones: number; aisles: number; racks: number; locations: number };
  offset: number;
  limit: number;
  locations: DesignerLocation[];
}

export interface DesignerPlan {
  kind: string;
  warehouse_id: number;
  counts: Record<string, number>;
  conflicts: { kind: string; message: string; code?: string }[];
  applicable: boolean;
  plan_digest?: string;
  objects: {
    locations?: Record<string, unknown>[];
    aisles?: Record<string, unknown>[];
    racks?: Record<string, unknown>[];
    zones?: Record<string, unknown>[];
    updates?: Record<string, unknown>[];
  };
}

export interface OccupancyRow extends DesignerLocation {
  on_hand_by_uom: { uom: string; qty: string }[];
  reserved_by_uom: { uom: string; qty: string }[];
  held_by_uom: { uom: string; qty: string }[];
  /** what this caller can see */
  occupied: boolean;
  /** what is really there: occupied / free / unknown (no authority to prove it) */
  physical_occupancy: 'occupied' | 'free' | 'unknown';
  hu_codes: string[];
  quality: string[];
  capacity_usage_pct: string | null;
  capacity_known: boolean;
  weight_used_kg: string | null;
  /** full physical layers in use; null for every row when other owners could be hidden */
  stack_layers_occupied: number | null;
  /** layers occupied by handling units this caller may see */
  visible_stack_layers_occupied: number | null;
  stack_max_layers: number | null;
  /** usage of the quantity this caller may see; the full number is `capacity_usage_pct` */
  visible_capacity_usage_pct: string | null;
}

export interface Occupancy {
  warehouse_id: number;
  total: number;
  page: { size: number; occupied: number; free: number };
  /** null when the caller cannot see every owner, so whole-range occupancy is unknowable */
  occupied: number | null;
  free: number | null;
  occupancy_known: boolean;
  /** false for any scoped caller: "no visible stock" is not "physically empty" */
  physical_known: boolean;
  /** whole-range facts this caller may see - never a claim that the rest is empty */
  visible: { occupied: number; not_occupied: number };
  scope: { global: boolean; owner_ids: number[]; owner_filter: number | null };
  rows: OccupancyRow[];
}

export interface DxfLayer { name: string; entities: number }

export interface DxfParsed {
  name: string;
  unit: string;
  unit_detected: string;
  metres_per_unit: string;
  layers: DxfLayer[];
  entities: {
    type: string;
    layer: string;
    points?: [number, number][];
    center?: [number, number];
    radius_m?: number;
    point?: [number, number];
    closed?: boolean;
  }[];
  bounds: { min_x: number; min_y: number; max_x: number; max_y: number };
  truncated: boolean;
  background_id?: number;
}

export interface LabelRow {
  code: string;
  barcode: string;
  profile_version: number;
  encoding: 'warehouse' | 'raw';
  symbology: string;
  svg: string;
  copies: number;
}

async function read<T>(token: string | null, capabilityId: string,
                       payload: Record<string, unknown>): Promise<T> {
  const response = await invokeRead<T>(token, capabilityId, payload);
  return response.result as T;
}

export function loadStructure(token: string | null, warehouseId: number,
                              options: { zoneId?: number; aisleId?: number; rackId?: number;
                                         levelNo?: number; search?: string; offset?: number;
                                         limit?: number } = {}) {
  return read<DesignerStructure>(token, 'CAP-DSN-001', {
    warehouse_id: warehouseId,
    ...(options.zoneId ? { zone_id: options.zoneId } : {}),
    ...(options.aisleId ? { aisle_id: options.aisleId } : {}),
    ...(options.rackId ? { rack_id: options.rackId } : {}),
    ...(options.levelNo ? { level_no: options.levelNo } : {}),
    ...(options.search ? { search: options.search } : {}),
    offset: options.offset ?? 0,
    limit: options.limit ?? 500,
  });
}

export function previewDesign(token: string | null, payload: Record<string, unknown>) {
  return read<DesignerPlan>(token, 'CAP-DSN-002', payload);
}

export function loadOccupancy(token: string | null, warehouseId: number,
                              options: { zoneId?: number; ownerId?: number;
                                         limit?: number } = {}) {
  return read<Occupancy>(token, 'CAP-DSN-007', {
    warehouse_id: warehouseId,
    ...(options.zoneId ? { zone_id: options.zoneId } : {}),
    ...(options.ownerId ? { owner_id: options.ownerId } : {}),
    limit: options.limit ?? 2000,
  });
}

export function parseDxf(token: string | null, warehouseId: number, content: string,
                         options: { unitOverride?: string; scale?: string; save?: boolean;
                                    name?: string } = {}) {
  return read<DxfParsed>(token, 'CAP-DSN-006', {
    warehouse_id: warehouseId,
    content_base64: content,
    ...(options.unitOverride ? { unit_override: options.unitOverride } : {}),
    ...(options.scale ? { scale: options.scale } : {}),
    ...(options.save ? { save: true } : {}),
    ...(options.name ? { name: options.name } : {}),
  });
}

export function loadLabels(token: string | null, warehouseId: number,
                           selection: { codes?: string[]; zoneId?: number; rackId?: number },
                           copies = 1) {
  return read<{ count: number; labels: LabelRow[] }>(token, 'CAP-DSN-008', {
    warehouse_id: warehouseId,
    ...(selection.codes ? { codes: selection.codes } : {}),
    ...(selection.zoneId ? { zone_id: selection.zoneId } : {}),
    ...(selection.rackId ? { rack_id: selection.rackId } : {}),
    copies,
  });
}

export async function excelBytes(token: string | null, warehouseId: number,
                                 action: 'template' | 'export'): Promise<{ filename: string; base64: string }> {
  const data = await read<{ filename: string; content_base64: string }>(
    token, 'CAP-DSN-005', { action, warehouse_id: warehouseId });
  return { filename: data.filename, base64: data.content_base64 };
}

export function previewWorkbook(token: string | null, warehouseId: number,
                                contentBase64: string) {
  return read<ImportPreview>(token, 'CAP-DSN-005', {
    action: 'import_preview', warehouse_id: warehouseId, content_base64: contentBase64 });
}

export function listDrafts(token: string | null, warehouseId: number, kind?: string) {
  return read<{ drafts: { id: number; kind: string; name: string; status: string;
                          created_at?: string }[] }>(
    token, 'CAP-DSN-004', { action: 'list', warehouse_id: warehouseId,
                            ...(kind ? { kind } : {}) });
}

export function getDraft(token: string | null, draftId: number) {
  return read<{ draft: { id: number; warehouse_id: number; kind: string; name: string;
                          status: string; payload: Record<string, unknown> } }>(
    token, 'CAP-DSN-004', { action: 'get', draft_id: draftId });
}

export function listBackgrounds(token: string | null, warehouseId: number) {
  return read<{ backgrounds: { id: number; name: string; payload: DxfParsed }[] }>(
    token, 'CAP-DSN-004', { action: 'list_backgrounds', warehouse_id: warehouseId });
}

export interface ImportBatch {
  warehouse_id: number;
  rows: number;
  rows_digest: string;
  /** fingerprint of the whole plan (warehouse + data + objects + before-facts) */
  plan_digest: string;
}

export interface ImportPreview {
  counts: Record<string, number>;
  conflicts: DesignerPlan['conflicts'];
  applicable: boolean;
  batch: ImportBatch;
  creates: Record<string, unknown>[];
  updates: Record<string, unknown>[];
}

export type { CapabilityEnvelope };
