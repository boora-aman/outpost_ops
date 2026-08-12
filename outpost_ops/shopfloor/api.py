# Copyright (c) 2026, Aman Boora and contributors
# For license information, please see license.txt
"""Shop-floor REST API.

This is the *only* surface the standalone React app talks to. Design rules:

* **Orchestrate, never reimplement.** Every stock movement is produced by
  ERPNext's own ``make_stock_entry`` and submitted as a standard Stock Entry, so
  valuation, the stock ledger and the GL are untouched. If ERPNext refuses
  (insufficient material, closed period, wrong warehouse) the operator sees
  ERPNext's refusal.
* **Permissions are checked here, not in the UI.** Every endpoint validates
  against the real DocTypes, so a curl request is held to the same rules as a
  form.
* **Every response is complete enough to render a screen.** A tablet on flaky
  wifi should never need a second round-trip to show correct numbers.

Realtime events are hints that something changed, never the data itself -- see
``shopfloor/realtime.py``.
"""

import frappe
from frappe import _
from frappe.utils import flt, now_datetime, nowdate

from outpost_ops.shopfloor.realtime import publish_work_order_update
from outpost_ops.utils.concurrency import retry_on_lock_conflict

OPEN_STATUSES = ("Not Started", "In Process")


# ---------------------------------------------------------------------------
# reads
# ---------------------------------------------------------------------------
@frappe.whitelist()
def get_work_orders(
	company: str | None = None,
	status: str | None = None,
	search: str | None = None,
	limit: int = 20,
	start: int = 0,
) -> dict:
	"""Work Order list for the shop-floor home screen.

	``get_list`` (not ``get_all``) so permissions and company isolation apply.
	"""
	filters = {"docstatus": 1}
	if company:
		filters["company"] = company
	if status:
		filters["status"] = status
	else:
		filters["status"] = ("in", OPEN_STATUSES)

	or_filters = None
	if search:
		or_filters = {
			"name": ("like", f"%{search}%"),
			"production_item": ("like", f"%{search}%"),
			"item_name": ("like", f"%{search}%"),
		}

	rows = frappe.get_list(
		"Work Order",
		filters=filters,
		or_filters=or_filters,
		fields=[
			"name",
			"status",
			"company",
			"production_item",
			"item_name",
			"bom_no",
			"qty",
			"produced_qty",
			"process_loss_qty",
			"material_transferred_for_manufacturing",
			"stock_uom",
			"planned_start_date",
			"actual_start_date",
			"wip_warehouse",
			"fg_warehouse",
			"source_warehouse",
			"skip_transfer",
		],
		order_by="planned_start_date asc, creation asc",
		limit_page_length=int(limit),
		limit_start=int(start),
		ignore_permissions=False,
	)

	for row in rows:
		row["pending_qty"] = max(flt(row.qty) - flt(row.produced_qty) - flt(row.process_loss_qty), 0)
		row["assigned_qty"] = get_assigned_qty(row.name)
		row["unassigned_qty"] = max(flt(row.qty) - row["assigned_qty"], 0)
		row["material_ok"] = materials_are_available(row)

	return {"work_orders": rows, "start": int(start), "limit": int(limit)}


@frappe.whitelist()
def get_work_order(name: str) -> dict:
	"""Everything one Work Order screen needs, in a single call."""
	work_order = frappe.get_doc("Work Order", name)
	work_order.check_permission("read")

	summary = {
		field: work_order.get(field)
		for field in (
			"name",
			"status",
			"company",
			"production_item",
			"item_name",
			"bom_no",
			"qty",
			"produced_qty",
			"process_loss_qty",
			"material_transferred_for_manufacturing",
			"stock_uom",
			"planned_start_date",
			"actual_start_date",
			"wip_warehouse",
			"fg_warehouse",
			"source_warehouse",
			"skip_transfer",
		)
	}
	summary["pending_qty"] = max(
		flt(work_order.qty) - flt(work_order.produced_qty) - flt(work_order.process_loss_qty), 0
	)
	summary["assigned_qty"] = get_assigned_qty(work_order.name)
	summary["unassigned_qty"] = max(flt(work_order.qty) - summary["assigned_qty"], 0)

	return {
		"work_order": summary,
		"materials": get_material_availability(work_order),
		"batches": get_batches(work_order.name),
		"production_log": get_production_log(work_order.name),
		"rejection_reasons": get_rejection_reasons(),
		"can_record": summary["pending_qty"] > 0 and work_order.status in OPEN_STATUSES,
		"server_time": str(now_datetime()),
	}


def get_assigned_qty(work_order: str) -> float:
	from outpost_ops.batch_ops.doctype.production_batch_assignment.production_batch_assignment import (
		get_assigned_qty as _assigned,
	)

	return _assigned(work_order)


def resolve_material_warehouse(work_order, item_source_warehouse: str | None) -> str | None:
	"""Where this raw material is drawn from.

	Row-level source warehouse wins; otherwise the Work Order's source warehouse
	(where the stock actually sits and where a shortage has to be solved); the WIP
	warehouse is the last resort, for Work Orders that define nothing else.

	Row-level source warehouse is frequently empty on a Work Order Item -- reading
	it alone reports a phantom shortage, because the WIP warehouse legitimately
	holds nothing until material is transferred into it.
	"""
	return item_source_warehouse or work_order.get("source_warehouse") or work_order.get("wip_warehouse")


def get_material_availability(work_order) -> list[dict]:
	"""Required vs actually-on-hand per raw material.

	Availability is read from ``Bin`` -- the same place ERPNext reads it.
	"""
	rows = []
	for item in work_order.required_items:
		warehouse = resolve_material_warehouse(work_order, item.source_warehouse)
		required = flt(item.required_qty) - flt(item.consumed_qty)
		available = flt(
			frappe.db.get_value("Bin", {"item_code": item.item_code, "warehouse": warehouse}, "actual_qty")
		)

		rows.append(
			{
				"item_code": item.item_code,
				"item_name": item.item_name,
				"warehouse": warehouse,
				"required_qty": flt(item.required_qty),
				"transferred_qty": flt(item.transferred_qty),
				"consumed_qty": flt(item.consumed_qty),
				"pending_qty": max(required, 0),
				"available_qty": available,
				"uom": item.stock_uom,
				"shortage_qty": max(required - available, 0),
				"is_available": available >= required,
			}
		)
	return rows


def materials_are_available(work_order_row) -> bool:
	"""Cheap green/red dot for the list screen.

	One query for the whole Work Order instead of a per-item loop, using the same
	warehouse resolution as ``resolve_material_warehouse``.
	"""
	shortage = frappe.db.sql(
		"""
		select 1
		from `tabWork Order Item` woi
		left join `tabBin` bin
			on bin.item_code = woi.item_code
			and bin.warehouse = coalesce(
				nullif(woi.source_warehouse, ''),
				nullif(%(source)s, ''),
				%(wip)s
			)
		where woi.parent = %(work_order)s
			and (woi.required_qty - woi.consumed_qty) > coalesce(bin.actual_qty, 0)
		limit 1
		""",
		{
			"work_order": work_order_row.name,
			"source": work_order_row.get("source_warehouse"),
			"wip": work_order_row.get("wip_warehouse"),
		},
	)
	return not shortage


def get_batches(work_order: str) -> list[dict]:
	from outpost_ops.batch_ops.doctype.production_batch_assignment.production_batch_assignment import (
		get_open_assignments,
	)

	return get_open_assignments(work_order)


def get_production_log(work_order: str, limit: int = 20) -> list[dict]:
	return frappe.get_all(
		"Shop Floor Production Entry",
		filters={"work_order": work_order},
		fields=[
			"name",
			"batch",
			"attempted_qty",
			"accepted_qty",
			"rejected_qty",
			"rejection_reason",
			"remarks",
			"operator",
			"posting_datetime",
			"stock_entry",
			"stock_entry_cancelled",
		],
		order_by="creation desc",
		limit_page_length=limit,
	)


def get_rejection_reasons() -> list[str]:
	return frappe.get_all("Production Rejection Reason", filters={"enabled": 1}, pluck="name")


# ---------------------------------------------------------------------------
# writes
# ---------------------------------------------------------------------------
@frappe.whitelist()
def start_production(work_order: str, qty: float | None = None) -> dict:
	"""Move raw material to the shop floor and mark the run started.

	For a Work Order that does not skip transfer this creates ERPNext's standard
	"Material Transfer for Manufacture" entry. For one that does, it only stamps
	the start time -- the material is consumed directly at production time.
	"""
	return retry_on_lock_conflict(_start_production, work_order=work_order, qty=qty)


def _start_production(work_order: str, qty: float | None = None) -> dict:
	from erpnext.manufacturing.doctype.work_order.work_order import make_stock_entry

	doc = frappe.get_doc("Work Order", work_order)
	doc.check_permission("submit")
	validate_open(doc)

	transfer = None
	if not doc.skip_transfer:
		pending_transfer = flt(doc.qty) - flt(doc.material_transferred_for_manufacturing)
		transfer_qty = flt(qty) if qty else pending_transfer

		if transfer_qty > pending_transfer:
			frappe.throw(
				_("Only {0} {1} still needs transferring for this Work Order.").format(
					flt(pending_transfer), doc.stock_uom or ""
				)
			)

		if transfer_qty > 0:
			entry = frappe.get_doc(
				make_stock_entry(doc.name, "Material Transfer for Manufacture", transfer_qty)
			)
			entry.insert()
			entry.submit()
			transfer = entry.name

	if not doc.actual_start_date:
		doc.db_set("actual_start_date", now_datetime(), update_modified=False)

	publish_work_order_update(doc.name, event="production_started")

	return {"work_order": work_order, "material_transfer": transfer, **get_work_order(work_order)}


@frappe.whitelist()
def record_production(
	work_order: str,
	qty: float,
	rejected_qty: float = 0,
	rejection_reason: str | None = None,
	remarks: str | None = None,
	batch: str | None = None,
	operator: str | None = None,
) -> dict:
	"""Record one production run.

	``qty`` is what the operator ran. ``rejected_qty`` of it failed QA, and is
	booked as ERPNext **process loss**: raw material is consumed for the full
	quantity, finished goods are received only for the accepted part. That is the
	standard mechanism, so yield reporting and costing stay correct.

	The batch comes from the reservation made before production; it is filled in
	automatically unless the operator picked one explicitly.
	"""
	return retry_on_lock_conflict(
		_record_production,
		work_order=work_order,
		qty=qty,
		rejected_qty=rejected_qty,
		rejection_reason=rejection_reason,
		remarks=remarks,
		batch=batch,
		operator=operator,
	)


def _record_production(
	work_order: str,
	qty: float,
	rejected_qty: float = 0,
	rejection_reason: str | None = None,
	remarks: str | None = None,
	batch: str | None = None,
	operator: str | None = None,
) -> dict:
	from erpnext.manufacturing.doctype.work_order.work_order import make_stock_entry

	qty = flt(qty)
	rejected_qty = flt(rejected_qty)

	doc = frappe.get_doc("Work Order", work_order)
	doc.check_permission("submit")
	validate_open(doc)
	validate_production_qty(doc, qty, rejected_qty, rejection_reason)

	entry = frappe.get_doc(make_stock_entry(doc.name, "Manufacture", qty))
	if rejected_qty:
		# ERPNext reduces the finished-goods row to (fg_completed_qty - process_loss_qty)
		# during validation, so the accepted quantity is what reaches stock.
		entry.process_loss_qty = rejected_qty
		entry.process_loss_percentage = flt(rejected_qty * 100 / qty) if qty else 0

	if batch:
		for row in entry.items:
			if row.t_warehouse and not row.s_warehouse and not row.is_scrap_item:
				row.batch_no = batch
				row.use_serial_batch_fields = 1

	entry.insert()
	entry.submit()

	accepted_qty = qty - rejected_qty
	used_batch = batch or get_entry_batch(entry)

	log = frappe.get_doc(
		{
			"doctype": "Shop Floor Production Entry",
			"work_order": doc.name,
			"production_item": doc.production_item,
			"item_name": doc.item_name,
			"company": doc.company,
			"batch": used_batch,
			"production_batch_assignment": frappe.db.get_value(
				"Production Batch Assignment", {"batch": used_batch, "docstatus": 1}, "name"
			)
			if used_batch
			else None,
			"attempted_qty": qty,
			"accepted_qty": accepted_qty,
			"rejected_qty": rejected_qty,
			"rejection_reason": rejection_reason,
			"remarks": remarks,
			"operator": operator or frappe.session.user,
			"posting_datetime": now_datetime(),
			"stock_entry": entry.name,
		}
	)
	log.flags.ignore_permissions = True
	log.insert()

	publish_work_order_update(doc.name, event="production_recorded")

	return {
		"stock_entry": entry.name,
		"production_entry": log.name,
		"batch": used_batch,
		"accepted_qty": accepted_qty,
		"rejected_qty": rejected_qty,
		**get_work_order(work_order),
	}


@frappe.whitelist()
def complete_production(work_order: str) -> dict:
	"""Close the run.

	ERPNext already flips a Work Order to Completed when the produced quantity is
	reached, so this endpoint stamps the end time and reports the real status
	rather than forcing one -- a shop-floor button must not be able to declare a
	half-finished order complete.
	"""
	doc = frappe.get_doc("Work Order", work_order)
	doc.check_permission("submit")

	produced = flt(doc.produced_qty) + flt(doc.process_loss_qty)
	if produced < flt(doc.qty):
		frappe.throw(
			_("{0} of {1} {2} accounted for. {3} still pending on this Work Order.").format(
				flt(produced), flt(doc.qty), doc.stock_uom or "", flt(doc.qty) - produced
			)
			+ "<br>"
			+ _("Record the remaining production, or ask a manager to close the Work Order."),
			title=_("Work Order Not Finished"),
		)

	if not doc.actual_end_date:
		doc.db_set("actual_end_date", now_datetime(), update_modified=False)

	publish_work_order_update(doc.name, event="production_completed")
	return get_work_order(work_order)


# ---------------------------------------------------------------------------
# validation helpers
# ---------------------------------------------------------------------------
def validate_open(doc):
	if doc.docstatus != 1:
		frappe.throw(_("Work Order {0} is not submitted.").format(doc.name))

	if doc.status in ("Stopped", "Closed", "Cancelled"):
		frappe.throw(
			_("Work Order {0} is {1}.").format(frappe.bold(doc.name), frappe.bold(_(doc.status))),
			title=_("Work Order Closed"),
		)


def validate_production_qty(doc, qty: float, rejected_qty: float, rejection_reason: str | None):
	if qty <= 0:
		frappe.throw(_("Production quantity must be greater than zero."))

	if rejected_qty < 0:
		frappe.throw(_("Rejected quantity cannot be negative."))

	if rejected_qty > qty:
		frappe.throw(
			_("Rejected quantity ({0}) cannot exceed the quantity produced ({1}).").format(
				flt(rejected_qty), flt(qty)
			)
		)

	if rejected_qty and not rejection_reason:
		frappe.throw(_("A rejection reason is required when rejected quantity is entered."))

	if rejection_reason and not frappe.db.exists(
		"Production Rejection Reason", {"name": rejection_reason, "enabled": 1}
	):
		frappe.throw(_("{0} is not an enabled rejection reason.").format(rejection_reason))

	pending = flt(doc.qty) - flt(doc.produced_qty) - flt(doc.process_loss_qty)
	if qty > pending:
		frappe.throw(
			_("Only {0} {1} remain on Work Order {2} ({3} produced, {4} rejected of {5}).").format(
				flt(pending),
				doc.stock_uom or "",
				frappe.bold(doc.name),
				flt(doc.produced_qty),
				flt(doc.process_loss_qty),
				flt(doc.qty),
			),
			title=_("Exceeds Work Order Quantity"),
		)


def get_entry_batch(entry) -> str | None:
	"""The batch that ended up on the finished-goods row."""
	from outpost_ops.utils.batch_refs import iter_batch_rows

	for row, batch in iter_batch_rows(entry):
		if row.get("t_warehouse") and not row.get("s_warehouse"):
			return batch
	return None


@frappe.whitelist()
def get_session_context() -> dict:
	"""Who am I, what may I do -- the app's single bootstrap call.

	Includes the CSRF token because a decoupled client has no Desk page to read it
	from. Frappe only enforces the token when the session already carries one, so a
	pure-API client often gets away without it -- until the same browser also opens
	the Desk, at which point every POST would start failing. Sending it always is
	the difference between "works on my machine" and "works".
	"""
	from frappe.sessions import get_csrf_token

	from outpost_ops.shopfloor.realtime import get_subscriptions
	from outpost_ops.utils.permissions import get_allowed_companies

	companies = get_allowed_companies() or frappe.get_list("Company", pluck="name")

	return {
		"csrf_token": get_csrf_token(),
		"realtime": get_subscriptions(),
		"user": frappe.session.user,
		"full_name": frappe.utils.get_fullname(frappe.session.user),
		"companies": companies,
		"default_company": frappe.defaults.get_user_default("Company")
		or (companies[0] if companies else None),
		"roles": frappe.get_roles(),
		"can_record_production": frappe.has_permission("Stock Entry", ptype="submit"),
		"can_assign_batch": frappe.has_permission("Production Batch Assignment", ptype="create"),
		"today": nowdate(),
		"realtime_event": "outpost_shopfloor_update",
	}
