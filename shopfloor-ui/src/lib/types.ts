/** Shapes returned by the Frappe endpoints in outpost_ops.shopfloor.api. */

export interface SessionContext {
  user: string;
  full_name: string;
  companies: string[];
  default_company: string | null;
  roles: string[];
  can_record_production: boolean;
  can_assign_batch: boolean;
  today: string;
  csrf_token: string;
  realtime: {
    /** Socket.io origin: the bench's socketio port in dev, same origin behind nginx. */
    url: string;
    /** Socket.io namespace, which Frappe sets to the site name for multi-tenancy. */
    namespace: string;
    detail_event: string;
    list_event: string;
    doctype: string;
    subscribe_doctype: string;
    subscribe_doc: string;
  };
}

export interface WorkOrderRow {
  name: string;
  status: string;
  company: string;
  production_item: string;
  item_name: string;
  bom_no: string;
  qty: number;
  produced_qty: number;
  process_loss_qty: number;
  material_transferred_for_manufacturing: number;
  stock_uom: string;
  planned_start_date: string | null;
  actual_start_date: string | null;
  wip_warehouse: string | null;
  fg_warehouse: string | null;
  source_warehouse: string | null;
  skip_transfer: number;
  pending_qty: number;
  assigned_qty: number;
  unassigned_qty: number;
  material_ok: boolean;
}

export interface MaterialRow {
  item_code: string;
  item_name: string;
  warehouse: string;
  required_qty: number;
  transferred_qty: number;
  consumed_qty: number;
  pending_qty: number;
  available_qty: number;
  uom: string;
  shortage_qty: number;
  is_available: boolean;
}

export interface BatchRow {
  name: string;
  batch: string;
  qty: number;
  produced_qty: number;
  pending_qty: number;
  status: string;
  manufacturing_date: string;
  expiry_date: string | null;
  company: string;
}

export interface ProductionLogRow {
  name: string;
  batch: string | null;
  attempted_qty: number;
  accepted_qty: number;
  rejected_qty: number;
  rejection_reason: string | null;
  remarks: string | null;
  operator: string;
  posting_datetime: string;
  stock_entry: string;
  stock_entry_cancelled: number;
}

export interface WorkOrderDetail {
  work_order: WorkOrderRow;
  materials: MaterialRow[];
  batches: BatchRow[];
  production_log: ProductionLogRow[];
  rejection_reasons: string[];
  can_record: boolean;
  server_time: string;
}

export interface AssignBatchResult {
  name: string;
  batch: string;
  qty: number;
  work_order: string;
  item_code: string;
  item_name: string;
  company: string;
  manufacturing_date: string;
  expiry_date: string | null;
  status: string;
  remaining_to_assign: number;
}

export interface BatchLabel {
  assignment: string;
  batch: string;
  item_code: string;
  item_name: string;
  work_order: string;
  company: string;
  company_abbr: string;
  qty: number;
  uom: string;
  manufacturing_date: string;
  expiry_date: string | null;
  status: string;
  operator: string;
  qr_payload: string;
  qr_svg: string;
  manufacturing_date_display: string;
  expiry_date_display: string;
}

/** Payload of the document-scoped realtime event. */
export interface ProductionEvent {
  event: string;
  work_order: string;
  company: string;
  status: string;
  qty: number;
  produced_qty: number;
  rejected_qty: number;
  pending_qty: number;
  by: string;
  at: string;
}
