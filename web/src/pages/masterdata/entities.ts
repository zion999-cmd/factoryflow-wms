/**
 * Master-data sections, declared once.
 *
 * Each section names the capability it calls and the fields it shows/accepts. The page then
 * renders a table and a create form from this description instead of hand-writing twelve
 * nearly identical screens (and drifting between them).
 */
import type { Option } from './lookups';

export type FieldKind = 'text' | 'number' | 'select' | 'flag' | 'table';

export interface FormField {
  name: string;
  label: string;
  kind: FieldKind;
  required?: boolean;
  options?: Option[];
  help?: string;
  /**
   * What the payload expects: a row id (`id`, default) or the master-data *code* (`code`,
   * e.g. a unit of measure). The select always works with ids; submit translates.
   */
  valueKind?: 'id' | 'code';
}

export interface ColumnDef {
  key: string;
  title: string;
  kind?: 'text' | 'code' | 'flag' | 'state' | 'dec';
}

/** One lifecycle operation, expressed in the entity's *own* capability vocabulary. */
export interface EntityAction {
  key: string;
  label: string;
  /** how to build the request payload from the row */
  payload: (row: Record<string, unknown>) => Record<string, unknown>;
  /** hide the action for rows in states it cannot apply to */
  visible?: (row: Record<string, unknown>) => boolean;
  danger?: boolean;
  confirm?: string;
}

export interface EntityDef {
  key: string;
  title: string;
  group: string;
  capability: string;
  list: Record<string, unknown>;
  /** result key holding the rows */
  rowsKey: string;
  /**
   * Entity name for the paged query surface (`CAP-CFG-003`). When present the list is read
   * server-side with search + offset/limit instead of loading the whole table; entities whose
   * contract still has no paged read (packaging specs, unit conversions) keep their own call.
   */
  query?: string;
  /** identifies a row for edit/action requests (code for structure, id for products) */
  identity: 'code' | 'product_id' | 'pair';
  /** what the detail drawer shows as the identity; defaults to code/id/pair */
  identityLabel?: (row: Record<string, unknown>) => string;
  columns: ColumnDef[];
  fields: FormField[];
  /** fields an existing row may change; absent means "create only" */
  editFields?: FormField[];
  actions: EntityAction[];
  searchKeys: string[];
  note?: string;
}

export function buildEntities(lookups: {
  sites: Option[];
  warehouses: Option[];
  zones: Option[];
  locations: Option[];
  owners: Option[];
  uoms: Option[];
  products: Option[];
}): EntityDef[] {
  return [
    {
      key: 'owner', title: '货主', group: '业务主体', capability: 'CAP-MD-012',
      query: 'owner',
      editFields: [
        { name: 'name', label: '名称', kind: 'text' },
      ],
      identity: 'code',
      actions: [
        { key: 'update', label: '保存修改',
          payload: (row) => ({ action: 'update', entity: 'owner', code: row.code }) },
        { key: 'disable', label: '停用', danger: true,
          payload: (row) => ({ action: 'disable', entity: 'owner', code: row.code }),
          visible: (row) => row.active !== false },
        { key: 'enable', label: '启用',
          payload: (row) => ({ action: 'enable', entity: 'owner', code: row.code }),
          visible: (row) => row.active === false },
      ],
      list: { action: 'list', entity: 'owner' }, rowsKey: 'rows',
      columns: [
        { key: 'code', title: '代码', kind: 'code' },
        { key: 'name', title: '名称' },
        { key: 'active', title: '启用', kind: 'flag' },
      ],
      fields: [
        { name: 'code', label: '代码', kind: 'text', required: true },
        { name: 'name', label: '名称', kind: 'text', required: true },
      ],
      searchKeys: ['code', 'name'],
      note: '货主是库存归属与授权隔离的基本单位；停用后不可再新建库存。',
    },
    {
      key: 'uom', title: '计量单位', group: '业务主体', capability: 'CAP-MD-012',
      query: 'uom',
      editFields: [
        { name: 'name', label: '名称', kind: 'text' },
        { name: 'decimals_allowed', label: '允许小数', kind: 'flag',
          help: '已被库存使用的单位不可切换该标志' },
      ],
      identity: 'code',
      actions: [
        { key: 'update', label: '保存修改',
          payload: (row) => ({ action: 'update', entity: 'uom', code: row.code }) },
        { key: 'disable', label: '停用', danger: true,
          payload: (row) => ({ action: 'disable', entity: 'uom', code: row.code }),
          visible: (row) => row.active !== false },
        { key: 'enable', label: '启用',
          payload: (row) => ({ action: 'enable', entity: 'uom', code: row.code }),
          visible: (row) => row.active === false },
      ],
      list: { action: 'list', entity: 'uom' }, rowsKey: 'rows',
      columns: [
        { key: 'code', title: '代码', kind: 'code' },
        { key: 'name', title: '名称' },
        { key: 'decimals_allowed', title: '允许小数', kind: 'flag' },
        { key: 'active', title: '启用', kind: 'flag' },
      ],
      fields: [
        { name: 'code', label: '代码', kind: 'text', required: true, help: '例如 EA / KG / L' },
        { name: 'name', label: '名称', kind: 'text', required: true },
        { name: 'decimals_allowed', label: '允许小数', kind: 'flag' },
      ],
      searchKeys: ['code', 'name'],
    },
    {
      key: 'site', title: '站点', group: '仓储结构', capability: 'CAP-MD-012',
      query: 'site',
      editFields: [
        { name: 'name', label: '名称', kind: 'text' },
        { name: 'timezone', label: '时区', kind: 'text' },
      ],
      identity: 'code',
      actions: [
        { key: 'update', label: '保存修改',
          payload: (row) => ({ action: 'update', entity: 'site', code: row.code }) },
        { key: 'disable', label: '停用', danger: true,
          payload: (row) => ({ action: 'disable', entity: 'site', code: row.code }),
          visible: (row) => row.active !== false },
        { key: 'enable', label: '启用',
          payload: (row) => ({ action: 'enable', entity: 'site', code: row.code }),
          visible: (row) => row.active === false },
      ],
      list: { action: 'list', entity: 'site' }, rowsKey: 'rows',
      columns: [
        { key: 'code', title: '代码', kind: 'code' },
        { key: 'name', title: '名称' },
        { key: 'timezone', title: '时区' },
        { key: 'active', title: '启用', kind: 'flag' },
      ],
      fields: [
        { name: 'code', label: '代码', kind: 'text', required: true },
        { name: 'name', label: '名称', kind: 'text', required: true },
        { name: 'timezone', label: '时区', kind: 'text', help: '默认 Asia/Shanghai' },
      ],
      searchKeys: ['code', 'name'],
    },
    {
      key: 'warehouse', title: '仓库', group: '仓储结构', capability: 'CAP-MD-012',
      query: 'warehouse',
      editFields: [
        { name: 'name', label: '名称', kind: 'text' },
      ],
      identity: 'code',
      actions: [
        { key: 'update', label: '保存修改',
          payload: (row) => ({ action: 'update', entity: 'warehouse', code: row.code }) },
        { key: 'disable', label: '停用', danger: true,
          payload: (row) => ({ action: 'disable', entity: 'warehouse', code: row.code }),
          visible: (row) => row.active !== false },
        { key: 'enable', label: '启用',
          payload: (row) => ({ action: 'enable', entity: 'warehouse', code: row.code }),
          visible: (row) => row.active === false },
      ],
      list: { action: 'list', entity: 'warehouse' }, rowsKey: 'rows',
      columns: [
        { key: 'code', title: '代码', kind: 'code' },
        { key: 'name', title: '名称' },
        { key: 'site_code', title: '站点' },
        { key: 'active', title: '启用', kind: 'flag' },
      ],
      fields: [
        { name: 'code', label: '代码', kind: 'text', required: true },
        { name: 'name', label: '名称', kind: 'text', required: true },
        { name: 'site_id', label: '站点', kind: 'select', options: lookups.sites },
      ],
      searchKeys: ['code', 'name'],
      note: '仓库是授权作用域与库存隔离的第一层；新建后需要给账号授权才能操作。',
    },
    {
      key: 'zone', title: '库区', group: '仓储结构', capability: 'CAP-MD-012',
      query: 'zone',
      editFields: [
        { name: 'name', label: '名称', kind: 'text' },
        { name: 'kind', label: '类型', kind: 'text' },
      ],
      identity: 'code',
      actions: [
        { key: 'update', label: '保存修改',
          payload: (row) => ({ action: 'update', entity: 'zone', code: row.code }) },
        { key: 'disable', label: '停用', danger: true,
          payload: (row) => ({ action: 'disable', entity: 'zone', code: row.code }),
          visible: (row) => row.active !== false },
        { key: 'enable', label: '启用',
          payload: (row) => ({ action: 'enable', entity: 'zone', code: row.code }),
          visible: (row) => row.active === false },
      ],
      list: { action: 'list', entity: 'zone' }, rowsKey: 'rows',
      columns: [
        { key: 'code', title: '代码', kind: 'code' },
        { key: 'name', title: '名称' },
        { key: 'kind', title: '类型', kind: 'state' },
        { key: 'warehouse_code', title: '仓库' },
      ],
      fields: [
        { name: 'warehouse_id', label: '仓库', kind: 'select', required: true,
          options: lookups.warehouses },
        { name: 'code', label: '代码', kind: 'text', required: true },
        { name: 'name', label: '名称', kind: 'text', required: true },
        { name: 'kind', label: '类型', kind: 'text', help: 'bulk / picking / staging / in_transit' },
      ],
      searchKeys: ['code', 'name'],
    },
    {
      key: 'location', title: '库位', group: '仓储结构', capability: 'CAP-MD-012',
      query: 'location',
      editFields: [
        { name: 'name', label: '名称', kind: 'text' },
        { name: 'mixing', label: '混放策略', kind: 'text' },
        { name: 'capacity', label: '容量', kind: 'text' },
        { name: 'capacity_uom', label: '容量单位', kind: 'text' },
        { name: 'pick_sequence', label: '拣货顺序', kind: 'number' },
      ],
      identity: 'code',
      actions: [
        { key: 'update', label: '保存修改',
          payload: (row) => ({ action: 'update', entity: 'location', code: row.code }) },
        { key: 'disable', label: '停用', danger: true,
          payload: (row) => ({ action: 'disable', entity: 'location', code: row.code }),
          visible: (row) => row.active !== false },
        { key: 'enable', label: '启用',
          payload: (row) => ({ action: 'enable', entity: 'location', code: row.code }),
          visible: (row) => row.active === false },
      ],
      list: { action: 'list', entity: 'location' }, rowsKey: 'rows',
      columns: [
        { key: 'code', title: '代码', kind: 'code' },
        { key: 'name', title: '名称' },
        { key: 'kind', title: '类型', kind: 'state' },
        { key: 'mixing', title: '混放' },
        { key: 'pick_sequence', title: '拣货顺序' },
        { key: 'capacity', title: '容量', kind: 'dec' },
      ],
      fields: [
        { name: 'warehouse_id', label: '仓库', kind: 'select', required: true,
          options: lookups.warehouses },
        { name: 'zone_id', label: '库区', kind: 'select', options: lookups.zones },
        { name: 'code', label: '代码', kind: 'text', required: true },
        { name: 'name', label: '名称', kind: 'text', required: true },
        { name: 'kind', label: '类型', kind: 'text', help: 'bulk / shelf / staging / dock' },
        { name: 'mixing', label: '混放策略', kind: 'text', help: 'mixed / single_product / single_lot' },
        { name: 'capacity', label: '容量', kind: 'text' },
        { name: 'capacity_uom', label: '容量单位', kind: 'text' },
        { name: 'pick_sequence', label: '拣货顺序', kind: 'number' },
      ],
      searchKeys: ['code', 'name'],
      note: '库位类型决定能否分配与存放；容量是业务约束，不是展示字段。',
    },
    {
      key: 'location_type', title: '库位类型', group: '仓储结构', capability: 'CAP-MD-012',
      query: 'location_type',
      editFields: [
        { name: 'name', label: '名称', kind: 'text' },
        { name: 'kind', label: '类型', kind: 'text' },
        { name: 'allocatable', label: '可分配', kind: 'flag' },
      ],
      identity: 'code',
      actions: [
        { key: 'update', label: '保存修改',
          payload: (row) => ({ action: 'update', entity: 'location_type', code: row.code }) },
        { key: 'disable', label: '停用', danger: true,
          payload: (row) => ({ action: 'disable', entity: 'location_type', code: row.code }),
          visible: (row) => row.active !== false },
        { key: 'enable', label: '启用',
          payload: (row) => ({ action: 'enable', entity: 'location_type', code: row.code }),
          visible: (row) => row.active === false },
      ],
      list: { action: 'list', entity: 'location_type' }, rowsKey: 'rows',
      columns: [
        { key: 'code', title: '代码', kind: 'code' },
        { key: 'name', title: '名称' },
        { key: 'kind', title: '类型', kind: 'state' },
        { key: 'allocatable', title: '可分配', kind: 'flag' },
      ],
      fields: [
        { name: 'code', label: '代码', kind: 'text', required: true },
        { name: 'name', label: '名称', kind: 'text', required: true },
        { name: 'kind', label: '类型', kind: 'text', help: 'shelf / floor / bin' },
        { name: 'allocatable', label: '可分配', kind: 'flag' },
      ],
      searchKeys: ['code', 'name'],
    },
    {
      key: 'product', title: '物料', group: '物料与包装', capability: 'CAP-MD-013',
      query: 'product',
      identity: 'product_id',
      editFields: [
        { name: 'name', label: '名称', kind: 'text' },
        { name: 'category', label: '类别', kind: 'text' },
        // Physical facts decide whether a location's limit can hold this product; unknown must
        // stay empty rather than become zero.
        { name: 'unit_net_weight_kg', label: '单位净重(kg)', kind: 'text',
          help: '未知留空；填写会按现存库存校验目标库位的承重' },
        { name: 'unit_volume_l', label: '单位体积(L)', kind: 'text', help: '未知留空' },
      ],
      actions: [
        { key: 'update', label: '保存修改',
          payload: (row) => ({ action: 'update', product_id: row.id }) },
        { key: 'flags', label: '维护追踪标志',
          payload: (row) => ({ action: 'set_flags', product_id: row.id }),
          visible: () => true },
        { key: 'disable', label: '停用', danger: true,
          payload: (row) => ({ action: 'disable', product_id: row.id }),
          visible: (row) => row.active !== false },
      ],
      list: { action: 'list' }, rowsKey: 'products',
      columns: [
        { key: 'sku', title: 'SKU', kind: 'code' },
        { key: 'name', title: '名称' },
        { key: 'uom', title: '基本单位', kind: 'code' },
        { key: 'owner_code', title: '货主' },
        { key: 'batch_tracked', title: '批次', kind: 'flag' },
        { key: 'serial_controlled', title: '序列号', kind: 'flag' },
        { key: 'inspection_required', title: '收货待检', kind: 'flag' },
        { key: 'active', title: '启用', kind: 'flag' },
      ],
      fields: [
        { name: 'sku', label: 'SKU', kind: 'text', required: true },
        { name: 'name', label: '名称', kind: 'text', required: true },
        { name: 'uom', label: '基本单位', kind: 'select', required: true, valueKind: 'code',
          options: lookups.uoms },
        { name: 'owner_id', label: '货主', kind: 'select', required: true, options: lookups.owners },
        { name: 'category', label: '类别', kind: 'text' },
        { name: 'batch_tracked', label: '批次管理', kind: 'flag' },
        { name: 'serial_controlled', label: '序列号管理', kind: 'flag' },
        { name: 'decimals_allowed', label: '允许小数', kind: 'flag' },
        { name: 'inspection_required', label: '收货必须待检', kind: 'flag',
          help: '开启后首次收货直接进入 QUARANTINE，不可分配' },
      ],
      searchKeys: ['sku', 'name', 'owner_code'],
      note: '已有库存的物料不允许修改追踪标志：历史必须保持真实。',
    },
    {
      key: 'packaging', title: '包装规格', group: '物料与包装', capability: 'CAP-MD-009',
      identity: 'code',
      actions: [
        { key: 'retire', label: '停用规格', danger: true,
          payload: (row) => ({ action: 'retire', product_id: row.product_id, code: row.code }),
          visible: (row) => row.active !== false },
        { key: 'enable', label: '启用规格',
          payload: (row) => ({ action: 'enable', product_id: row.product_id, code: row.code }),
          visible: (row) => row.active === false },
      ],
      list: { action: 'list' }, rowsKey: 'specs',
      columns: [
        { key: 'code', title: '代码', kind: 'code' },
        { key: 'product_id', title: '物料 ID' },
        { key: 'qty_per', title: '每包数量', kind: 'dec' },
        { key: 'uom', title: '单位', kind: 'code' },
      ],
      fields: [
        { name: 'product_id', label: '物料', kind: 'select', required: true,
          options: lookups.products },
        { name: 'code', label: '代码', kind: 'text', required: true },
        { name: 'qty_per', label: '每包数量', kind: 'text', required: true },
        { name: 'uom', label: '单位', kind: 'select', required: true, valueKind: 'code',
          options: lookups.uoms },
      ],
      searchKeys: ['code'],
      note: '换算必须精确；规格只用于装箱换算，库存仍以基本单位记账。',
    },
    {
      key: 'conversion', title: '单位换算', group: '物料与包装', capability: 'CAP-MD-010',
      identity: 'pair',
      identityLabel: (row) => `${String(row.from_uom)} → ${String(row.to_uom)}`,
      // The contract (CAP-MD-010) offers create + list only. A conversion that stock has been
      // posted through must not be rewritten or deleted, so no edit/retire action is offered
      // rather than advertising something the server would refuse.
      actions: [],
      list: { action: 'list' }, rowsKey: 'conversions',
      columns: [
        { key: 'from_uom', title: '从' },
        { key: 'to_uom', title: '到' },
        { key: 'factor', title: '系数', kind: 'dec' },
        { key: 'exact', title: '精确', kind: 'flag' },
        { key: 'active', title: '启用', kind: 'flag' },
      ],
      fields: [
        { name: 'from_uom', label: '从单位', kind: 'select', required: true,
          valueKind: 'code', options: lookups.uoms },
        { name: 'to_uom', label: '到单位', kind: 'select', required: true,
          valueKind: 'code', options: lookups.uoms },
        { name: 'factor', label: '系数', kind: 'text', required: true,
          help: '1 从单位 = N 到单位；必须为正且精确，库存不接受四舍五入的换算' },
      ],
      searchKeys: ['from_uom', 'to_uom'],
      note: '换算只允许新建：已被库存记过账的换算关系不允许改写或删除；'
        + '非法换算（同单位、非正系数、重复）会被拒绝。',
    },
    {
            key: 'hu_type', title: 'HU 类型', group: '物流单元', capability: 'CAP-HU-008',
      query: 'hu_type',
      identity: 'code',
      editFields: [
        { name: 'name', label: '名称', kind: 'text' },
        { name: 'mixing_policy', label: '混装策略', kind: 'text',
          help: 'SINGLE_IDENTITY / SINGLE_PRODUCT / MIXED_PRODUCT' },
        { name: 'max_weight_kg', label: '最大承重(kg)', kind: 'text' },
        { name: 'capacity_l', label: '容积(L)', kind: 'text' },
        { name: 'can_hold', label: '可容纳类型', kind: 'text', help: '逗号分隔；留空=禁止嵌套' },
      ],
      actions: [
        { key: 'update', label: '保存修改', payload: (row) => ({ action: 'update', code: row.code }) },
        { key: 'disable', label: '停用', danger: true,
          payload: (row) => ({ action: 'disable', code: row.code }),
          visible: (row) => row.status !== 'disabled' },
        { key: 'enable', label: '启用',
          payload: (row) => ({ action: 'enable', code: row.code }),
          visible: (row) => row.status === 'disabled' },
      ],
      list: { action: 'list' }, rowsKey: 'hu_types',
      columns: [
        { key: 'code', title: '代码', kind: 'code' },
        { key: 'name', title: '名称' },
        { key: 'mixing_policy', title: '混装策略', kind: 'state' },
        { key: 'can_hold', title: '可容纳' },
        { key: 'status', title: '状态', kind: 'state' },
      ],
      fields: [
        { name: 'code', label: '代码', kind: 'text', required: true },
        { name: 'name', label: '名称', kind: 'text', required: true },
        { name: 'mixing_policy', label: '混装策略', kind: 'text',
          help: 'SINGLE_IDENTITY / SINGLE_PRODUCT / MIXED_PRODUCT' },
        { name: 'max_weight_kg', label: '最大承重(kg)', kind: 'text' },
        { name: 'capacity_l', label: '容积(L)', kind: 'text' },
        { name: 'can_hold', label: '可容纳类型', kind: 'text',
          help: '逗号分隔，留空表示禁止嵌套' },
      ],
      searchKeys: ['code', 'name'],
      note: '空 can_hold 表示禁止嵌套（P0005.2 决策）。',
    },
    {
      key: 'carrier', title: '载具', group: '物流单元', capability: 'CAP-HU-009',
      query: 'carrier',
      identity: 'code',
      editFields: [
        { name: 'model', label: '型号', kind: 'text' },
        { name: 'tare_weight_kg', label: '自重(kg)', kind: 'text' },
        { name: 'max_weight_kg', label: '额定载重(kg)', kind: 'text' },
      ],
      actions: [
        { key: 'update', label: '保存修改',
          payload: (row) => ({ action: 'update', carrier_code: row.code }) },
        { key: 'retire', label: '报废', danger: true,
          payload: (row) => ({ action: 'retire', carrier_code: row.code }),
          visible: (row) => row.carrier_status === 'available' },
        { key: 'recover', label: '回收',
          payload: (row) => ({ action: 'recover', carrier_code: row.code }),
          visible: (row) => row.carrier_status === 'departed' },
      ],
      list: { action: 'list' }, rowsKey: 'carriers',
      columns: [
        { key: 'code', title: '代码', kind: 'code' },
        { key: 'carrier_type', title: '类型', kind: 'state' },
        { key: 'model', title: '型号' },
        { key: 'carrier_status', title: '状态', kind: 'state' },
        { key: 'current_hu_id', title: '当前 HU' },
      ],
      fields: [
        { name: 'carrier_code', label: '载具代码', kind: 'text', required: true },
        { name: 'carrier_type', label: '类型', kind: 'text', help: 'pallet / trolley / cart' },
        { name: 'model', label: '型号', kind: 'text' },
        { name: 'owner_id', label: '货主', kind: 'select', options: lookups.owners },
        { name: 'tare_weight_kg', label: '自重(kg)', kind: 'text' },
        { name: 'max_weight_kg', label: '额定载重(kg)', kind: 'text' },
      ],
      searchKeys: ['code', 'model'],
    },
  ];
}
