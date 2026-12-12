/**
 * Foundation configuration API (P0007 `CAP-CFG-*`).
 *
 * Reads go through `invokeRead` and writes through `useSubmission().write()`, exactly like every
 * other screen: a definition or partner change is a business submission with one stable reference,
 * not a direct database call. Nothing here decides a rule — the server owns validation, version
 * checks and the impact digest.
 */
import { invokeRead } from './commands';

export type DefinitionKind = 'fixed' | 'configurable';

export interface DefinitionGroupRow {
  code: string;
  name: string;
  kind: DefinitionKind;
  editable: boolean;
  description: string;
  item_count: number;
}

export interface DefinitionItemRow {
  group: string;
  code: string;
  name: string;
  description: string;
  sort_order: number;
  active: boolean;
  version: number;
  editable: boolean;
  source: 'system' | 'configurable';
}

export interface MasterDataRow {
  entity: string;
  id: number;
  code: string | null;
  name: string | null;
  active: boolean;
  [key: string]: unknown;
}

export interface MasterDataPage {
  total: number;
  offset: number;
  limit: number;
  rows: MasterDataRow[];
}

export interface PartnerRow {
  id: number;
  code: string;
  name: string;
  active: boolean;
  version: number;
  roles: string[];
  owner_ids: number[];
  owners: { id: number; code: string | null }[];
}

export interface OnboardingTemplate {
  code: string;
  name: string;
  description: string;
  areas: { code: string; name: string; kind: string; description: string }[];
}

export interface TemplatePreview {
  template: { code: string; name: string; version: number };
  warehouse: { id: number; code: string; name: string };
  objects: { entity: string; code: string; name: string; kind: string; action: string }[];
  conflicts: { area: string; reason: string }[];
  digest: string;
}

export interface WarehouseCheck {
  code: string;
  name: string;
  status: 'pass' | 'warning' | 'unknown' | 'not_applicable' | 'blocker';
  detail: string;
  fix: string | null;
}

export interface WarehouseCheckReport {
  warehouse: { id: number; code: string; name: string };
  checks: WarehouseCheck[];
  summary: { blockers: number; warnings: number; unknown: number; ready: boolean };
}

export interface ImpactPreview {
  entity: string;
  id: number;
  allowed: boolean;
  blockers: { code: string; detail: string; fix: string | null }[];
  warnings: { code: string; detail: string; fix: string | null }[];
  digest: string;
  current: Record<string, unknown>;
}

export interface ImportRowResult {
  row: number;
  action: 'create' | 'update' | 'conflict' | 'invalid';
  reason?: string;
}

export interface ImportPreview {
  dataset: string;
  rows: ImportRowResult[];
  summary: { create: number; update: number; conflict: number; invalid: number; total: number };
  digest: string;
}

// --------------------------------------------------------------------------- definitions

export function loadDefinitionGroups(token: string | null) {
  return invokeRead<{ groups: DefinitionGroupRow[] }>(token, 'CAP-CFG-001',
    { action: 'list_groups' });
}

export function loadDefinitionItems(token: string | null, group: string,
                                    options: { search?: string; active?: boolean;
                                      offset?: number; limit?: number } = {}) {
  return invokeRead<{ group: string; kind: DefinitionKind; editable: boolean; total: number;
    offset: number; limit: number; rows: DefinitionItemRow[] }>(token, 'CAP-CFG-001', {
    action: 'list_items', group, search: options.search || undefined,
    active: options.active, offset: options.offset ?? 0, limit: options.limit ?? 50,
  });
}

// --------------------------------------------------------------------------- master data

export function loadMasterDataPage(token: string | null,
                                   options: { entity: string; search?: string;
                                     warehouseId?: number | null; ownerId?: number | null;
                                     active?: boolean; offset?: number; limit?: number }) {
  return invokeRead<MasterDataPage>(token, 'CAP-CFG-003', {
    action: 'list', entity: options.entity, search: options.search || undefined,
    warehouse_id: options.warehouseId ?? undefined, owner_id: options.ownerId ?? undefined,
    active: options.active, offset: options.offset ?? 0, limit: options.limit ?? 30,
  });
}

// --------------------------------------------------------------------------- partners

/** Resolve one master-data record by its stable identity (id or complete business key). */
export function describeMasterData(token: string | null, entity: string,
                                   code: string, warehouseId?: number | null) {
  return invokeRead<{ entity: string; row: MasterDataRow }>(token, 'CAP-CFG-003', {
    action: 'describe', entity, code, warehouse_id: warehouseId ?? undefined,
  });
}

export function loadPartners(token: string | null,
                             options: { search?: string; ownerId?: number | null;
                               active?: boolean; offset?: number; limit?: number } = {}) {
  return invokeRead<{ total: number; offset: number; limit: number; rows: PartnerRow[] }>(
    token, 'CAP-CFG-003', {
      action: 'list', entity: 'partner', search: options.search || undefined,
      owner_id: options.ownerId ?? undefined, active: options.active,
      offset: options.offset ?? 0, limit: options.limit ?? 30,
    });
}

// --------------------------------------------------------------------------- onboarding

export function loadTemplates(token: string | null) {
  return invokeRead<{ templates: OnboardingTemplate[] }>(token, 'CAP-CFG-005',
    { action: 'list_templates' });
}

export function previewTemplate(token: string | null, templateCode: string,
                                warehouseId: number, areaCodes?: string[]) {
  return invokeRead<TemplatePreview>(token, 'CAP-CFG-005', {
    action: 'preview', template_code: templateCode, warehouse_id: warehouseId,
    area_codes: areaCodes?.length ? areaCodes : undefined,
  });
}

export function checkWarehouse(token: string | null, warehouseId: number,
                               ownerId?: number | null) {
  return invokeRead<WarehouseCheckReport>(token, 'CAP-CFG-005', {
    action: 'check', warehouse_id: warehouseId, owner_id: ownerId ?? undefined,
  });
}

export function previewImpact(token: string | null, entity: string, id: number,
                              changes: Record<string, unknown>) {
  return invokeRead<ImpactPreview>(token, 'CAP-CFG-004', { entity, id, changes });
}
