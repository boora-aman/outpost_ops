# Copyright (c) 2026, Aman Boora and contributors
# For license information, please see license.txt
"""Wire the pre-production batch reservation into ERPNext's own manufacturing.

The Manufacture Stock Entry stays a completely standard document -- we only make
sure it uses the batch that was already reserved (and printed on labels) instead
of minting a fresh one on submit, and we keep the assignment's produced quantity
in step with the stock ledger.
"""

import frappe
from frappe import _
from frappe.utils import flt

from outpost_ops.batch_ops.doctype.batch_ops_settings.batch_ops_settings import get_setting
from outpost_ops.batch_ops.doctype.production_batch_assignment.production_batch_assignment import (
	get_open_assignments,
)
from outpost_ops.utils.batch_refs import get_batch_meta, iter_batch_rows


def validate(doc, method=None):
	"""Runs on every Stock Entry save."""
	validate_batches_against_company(doc)

	# Manufacturing rules run before the generic provisional guard so the operator
	# gets the specific message ("batch not reserved for this Work Order") rather
	# than the generic one ("provisional batch"), which is true but less useful.
	if doc.purpose == "Manufacture" and doc.work_order:
		apply_assigned_batches(doc)

	validate_no_provisional_consumption(doc)


def on_submit(doc, method=None):
	refresh_assignments(doc)


def before_cancel(doc, method=None):
	"""Remember which batches this entry touched.

	ERPNext clears ``batch_no`` and ``serial_and_batch_bundle`` from the item rows
	while cancelling, so by the time ``on_cancel`` runs there is nothing left to
	read. This is the last moment the rows still say which batches were produced.
	"""
	doc.flags.outpost_affected_batches = sorted({batch for _row, batch in iter_batch_rows(doc)})


def on_cancel(doc, method=None):
	refresh_assignments(doc)
	flag_cancelled_production_log(doc)


def flag_cancelled_production_log(doc):
	"""Mark the shop-floor log rows whose Stock Entry was cancelled.

	The log row itself is kept: the attempt happened, an operator recorded it, and
	an audit trail that deletes inconvenient history is not an audit trail.
	"""
	for name in frappe.get_all(
		"Shop Floor Production Entry", filters={"stock_entry": doc.name}, pluck="name"
	):
		frappe.db.set_value("Shop Floor Production Entry", name, "stock_entry_cancelled", 1)


# ---------------------------------------------------------------------------
# manufacture: use the reserved batch
# ---------------------------------------------------------------------------
def apply_assigned_batches(doc):
	assignments = [row for row in get_open_assignments(doc.work_order) if row.get("status") != "Cancelled"]
	fg_rows = get_finished_goods_rows(doc)

	if not fg_rows:
		return

	pending = {row["batch"]: flt(row["pending_qty"]) for row in assignments if row.get("batch")}
	by_batch = {row["batch"]: row for row in assignments if row.get("batch")}

	for row in fg_rows:
		if not batch_tracked(row.item_code):
			continue

		if row.batch_no:
			validate_row_batch(doc, row, by_batch, pending)
			continue

		if not assignments:
			if get_setting("enforce_batch_assignment"):
				frappe.throw(
					_("No batch has been reserved for Work Order {0}.").format(frappe.bold(doc.work_order))
					+ "<br>"
					+ _(
						"Create a Production Batch Assignment first -- the batch number has to exist before production so it can be printed on the label."
					),
					title=_("Batch Assignment Required"),
				)
			return

		if not get_setting("auto_fill_batch"):
			continue

		batch = pick_batch_for_row(row, pending)
		if not batch:
			frappe.throw(
				_("Reserved batches for Work Order {0} cannot cover {1} {2} of {3}.").format(
					frappe.bold(doc.work_order), flt(row.qty), row.uom or "", frappe.bold(row.item_code)
				)
				+ "<br>"
				+ _("Pending per batch: {0}").format(
					", ".join(f"{b}: {flt(q)}" for b, q in pending.items() if q > 0) or _("none")
				)
				+ "<br>"
				+ _("Reserve another batch, or split this row so each row fits one batch."),
				title=_("Reserved Batch Quantity Insufficient"),
			)

		row.batch_no = batch
		# Tell ERPNext to honour the plain batch field rather than building its own
		# bundle with a newly generated batch.
		row.use_serial_batch_fields = 1
		pending[batch] -= flt(row.qty)


def get_finished_goods_rows(doc) -> list:
	"""Incoming finished-goods rows of a Manufacture entry (not scrap)."""
	return [row for row in doc.items if row.t_warehouse and not row.s_warehouse and not row.is_scrap_item]


def pick_batch_for_row(row, pending: dict) -> str | None:
	"""Oldest reserved batch with enough quantity left for this row."""
	for batch, qty in pending.items():
		if flt(qty) >= flt(row.qty) - 0.0000001:
			return batch
	return None


def validate_row_batch(doc, row, by_batch: dict, pending: dict):
	"""A hand-picked batch must belong to this Work Order and have room left."""
	assignment = by_batch.get(row.batch_no)

	if not assignment:
		if not get_setting("enforce_batch_assignment"):
			return
		frappe.throw(
			_("Batch {0} is not reserved for Work Order {1}.").format(
				frappe.bold(row.batch_no), frappe.bold(doc.work_order)
			)
			+ "<br>"
			+ _("Use one of: {0}").format(", ".join(by_batch.keys()) or _("no reserved batch")),
			title=_("Batch Not Reserved For This Work Order"),
		)

	available = flt(pending.get(row.batch_no))
	if flt(row.qty) > available + 0.0000001:
		frappe.throw(
			_(
				"Batch {0} was reserved for {1} and {2} is already produced, so only {3} may be entered."
			).format(
				frappe.bold(row.batch_no),
				flt(assignment["qty"]),
				flt(assignment["produced_qty"]),
				frappe.bold(available),
			),
			title=_("Production Exceeds Reserved Batch Quantity"),
		)

	row.use_serial_batch_fields = 1
	pending[row.batch_no] = available - flt(row.qty)


# ---------------------------------------------------------------------------
# guards that apply to every stock entry
# ---------------------------------------------------------------------------
def validate_no_provisional_consumption(doc):
	"""A batch that only exists as a printed label must not move stock.

	The one legitimate exception is the entry that brings it into existence: an
	incoming finished-goods row of the Manufacture entry for its own Work Order.
	"""
	if not get_setting("block_provisional_batch"):
		return

	refs = list(iter_batch_rows(doc))
	meta = get_batch_meta([batch for _row, batch in refs])

	for row, batch in refs:
		info = meta.get(batch)
		if not info:
			continue

		if info.custom_batch_state == "Cancelled":
			frappe.throw(
				_(
					"Batch {0} was released when its batch assignment was cancelled and can no longer be used."
				).format(frappe.bold(batch)),
				title=_("Batch Cancelled"),
			)

		if info.custom_batch_state != "Provisional":
			continue

		is_own_production = (
			doc.doctype == "Stock Entry"
			and doc.purpose == "Manufacture"
			and info.custom_work_order
			and info.custom_work_order == doc.work_order
			and row.get("t_warehouse")
			and not row.get("s_warehouse")
		)
		if is_own_production:
			continue

		frappe.throw(
			_(
				"Batch {0} is only reserved for labelling -- no production has been recorded against it yet."
			).format(frappe.bold(batch))
			+ "<br>"
			+ _("Record production on Work Order {0} before using this batch.").format(
				info.custom_work_order or ""
			),
			title=_("Provisional Batch"),
		)


def validate_batches_against_company(doc):
	"""Cross-company leak guard.

	Enforced on the document, not in the UI, so a direct REST call is refused the
	same way a form submission is.
	"""
	if not get_setting("enforce_company_isolation"):
		return

	company = doc.get("company")
	if not company:
		return

	refs = list(iter_batch_rows(doc))
	meta = get_batch_meta([batch for _row, batch in refs])

	for _row, batch in refs:
		info = meta.get(batch)
		if not info or not info.custom_company:
			continue

		if info.custom_company != company:
			frappe.throw(
				_("Batch {0} belongs to {1} and cannot be used in a {2} transaction.").format(
					frappe.bold(batch),
					frappe.bold(info.custom_company),
					frappe.bold(company),
				),
				title=_("Cross Company Batch"),
			)


# ---------------------------------------------------------------------------
# keep assignments in step with the ledger
# ---------------------------------------------------------------------------
def refresh_assignments(doc):
	"""Recompute produced qty for every assignment this entry touched."""
	if doc.doctype != "Stock Entry":
		return

	# Rows first; on cancel they are already wiped, so fall back to what
	# before_cancel recorded, and finally to every assignment of the Work Order.
	batches = {batch for _row, batch in iter_batch_rows(doc)}
	batches |= set(doc.flags.get("outpost_affected_batches") or [])

	if not batches and doc.get("work_order"):
		batches = set(
			frappe.get_all(
				"Production Batch Assignment",
				filters={"work_order": doc.work_order, "docstatus": 1},
				pluck="batch",
			)
		)

	if not batches:
		return

	assignments = frappe.get_all(
		"Production Batch Assignment",
		filters={"batch": ("in", list(batches)), "docstatus": 1},
		pluck="name",
	)

	for name in assignments:
		frappe.get_doc("Production Batch Assignment", name).update_produced_qty()

	if assignments and doc.work_order:
		publish_production_update(doc.work_order)


def publish_production_update(work_order: str):
	"""Announce the change to the shop-floor app.

	Delegated to shopfloor.realtime so Desk-driven and app-driven production emit
	byte-identical events -- a tablet cannot tell (or need to care) whether the
	Stock Entry came from a form or from the API.
	"""
	from outpost_ops.shopfloor.realtime import publish_work_order_update

	publish_work_order_update(work_order, event="stock_entry_updated")


def batch_tracked(item_code: str) -> bool:
	return bool(frappe.get_cached_value("Item", item_code, "has_batch_no"))
