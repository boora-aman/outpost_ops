/**
 * The only way this app talks to ERPNext: whitelisted REST endpoints.
 *
 * No Frappe JavaScript is loaded, no Desk page hosts this bundle, and nothing is
 * written to the database except through these calls -- which is what makes the
 * client genuinely decoupled rather than a Desk page in disguise.
 */

import type {
  AssignBatchResult,
  BatchLabel,
  SessionContext,
  WorkOrderDetail,
  WorkOrderRow,
} from "./types";

const METHOD = "/api/method";

/**
 * CSRF token for unsafe requests.
 *
 * Frappe only enforces it when the session already carries one -- which happens as
 * soon as the same browser opens the Desk. Sending it on every write means the app
 * behaves identically either way.
 */
let csrfToken: string | null = null;

export function setCsrfToken(token: string | null) {
  csrfToken = token ?? null;
}

export class ApiError extends Error {
  readonly status: number;
  readonly exceptionType?: string;

  constructor(message: string, status: number, exceptionType?: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.exceptionType = exceptionType;
  }

  /** A stale session, as opposed to a rejected action. */
  get isAuthError() {
    return this.status === 401 || this.status === 403;
  }
}

/** Frappe returns its user-facing messages as HTML inside a JSON envelope. */
function extractMessage(payload: unknown, fallback: string): string {
  const asRecord = payload as Record<string, unknown> | null;
  if (!asRecord) return fallback;

  const messages = asRecord._server_messages;
  if (typeof messages === "string") {
    try {
      const parsed: unknown = JSON.parse(messages);
      if (Array.isArray(parsed) && parsed.length) {
        const first: unknown = typeof parsed[0] === "string" ? JSON.parse(parsed[0]) : parsed[0];
        const message = (first as Record<string, unknown>)?.message;
        if (typeof message === "string") return stripHtml(message);
      }
    } catch {
      /* fall through to the other shapes below */
    }
  }

  if (typeof asRecord.exception === "string" && asRecord.exception) {
    return stripHtml(asRecord.exception.replace(/^[\w.]*Error:\s*/, ""));
  }
  if (typeof asRecord.message === "string") return stripHtml(asRecord.message);

  return fallback;
}

function stripHtml(html: string): string {
  return html
    .replace(/<br\s*\/?>/gi, "\n")
    .replace(/<[^>]*>/g, "")
    .replace(/&nbsp;/g, " ")
    .replace(/&amp;/g, "&")
    .replace(/&lt;/g, "<")
    .replace(/&gt;/g, ">")
    .trim();
}

async function request<T>(path: string, options: RequestInit = {}): Promise<T> {
  const headers: Record<string, string> = {
    Accept: "application/json",
    ...(options.headers as Record<string, string> | undefined),
  };

  const isWrite = (options.method ?? "GET").toUpperCase() !== "GET";
  if (isWrite) {
    headers["Content-Type"] = "application/json";
    if (csrfToken) headers["X-Frappe-CSRF-Token"] = csrfToken;
  }

  const response = await fetch(path, {
    // Session cookie based auth: same origin in dev (via the Vite proxy) and in
    // production (served from the app's public folder), so no CORS is involved.
    credentials: "include",
    ...options,
    headers,
  });

  let payload: unknown = null;
  try {
    payload = await response.json();
  } catch {
    payload = null;
  }

  if (!response.ok) {
    const asRecord = payload as Record<string, unknown> | null;
    throw new ApiError(
      extractMessage(payload, `${response.status} ${response.statusText}`),
      response.status,
      typeof asRecord?.exc_type === "string" ? asRecord.exc_type : undefined,
    );
  }

  return (payload as { message: T }).message;
}

function get<T>(method: string, params: Record<string, unknown> = {}): Promise<T> {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== null && value !== "") query.set(key, String(value));
  }
  const suffix = query.toString() ? `?${query.toString()}` : "";
  return request<T>(`${METHOD}/${method}${suffix}`);
}

function post<T>(method: string, body: Record<string, unknown> = {}): Promise<T> {
  return request<T>(`${METHOD}/${method}`, { method: "POST", body: JSON.stringify(body) });
}

// ---------------------------------------------------------------------------
// session
// ---------------------------------------------------------------------------
export async function login(usr: string, pwd: string): Promise<void> {
  await request<unknown>(`${METHOD}/login`, {
    method: "POST",
    body: JSON.stringify({ usr, pwd }),
    headers: { "Content-Type": "application/json" },
  });
}

export async function logout(): Promise<void> {
  await get<unknown>("logout");
  setCsrfToken(null);
}

export async function getSession(): Promise<SessionContext> {
  const context = await get<SessionContext>("outpost_ops.shopfloor.api.get_session_context");
  setCsrfToken(context.csrf_token);
  return context;
}

// ---------------------------------------------------------------------------
// work orders
// ---------------------------------------------------------------------------
export function getWorkOrders(params: {
  company?: string;
  search?: string;
  status?: string;
  limit?: number;
  start?: number;
}): Promise<{ work_orders: WorkOrderRow[]; start: number; limit: number }> {
  return get("outpost_ops.shopfloor.api.get_work_orders", params);
}

export function getWorkOrder(name: string): Promise<WorkOrderDetail> {
  return get("outpost_ops.shopfloor.api.get_work_order", { name });
}

export function startProduction(workOrder: string, qty?: number): Promise<WorkOrderDetail> {
  return post("outpost_ops.shopfloor.api.start_production", { work_order: workOrder, qty });
}

export function recordProduction(payload: {
  work_order: string;
  qty: number;
  rejected_qty?: number;
  rejection_reason?: string | null;
  remarks?: string | null;
  batch?: string | null;
}): Promise<WorkOrderDetail & { stock_entry: string; production_entry: string; batch: string }> {
  return post("outpost_ops.shopfloor.api.record_production", payload);
}

export function completeProduction(workOrder: string): Promise<WorkOrderDetail> {
  return post("outpost_ops.shopfloor.api.complete_production", { work_order: workOrder });
}

// ---------------------------------------------------------------------------
// batches
// ---------------------------------------------------------------------------
export function assignBatch(payload: {
  work_order: string;
  qty: number;
  manufacturing_date?: string;
  remarks?: string | null;
}): Promise<AssignBatchResult> {
  return post("outpost_ops.batch_ops.api.assign_batch", payload);
}

export function getBatchLabel(assignment: string): Promise<BatchLabel> {
  return get("outpost_ops.batch_ops.label.get_label_data", { assignment });
}

export function getPrintUrl(assignment: string): Promise<string> {
  return get("outpost_ops.batch_ops.label.get_print_url", { assignment });
}
