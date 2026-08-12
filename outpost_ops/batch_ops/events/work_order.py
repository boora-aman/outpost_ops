# Copyright (c) 2026, Aman Boora and contributors
# For license information, please see license.txt
"""Keep batch reservations honest when the Work Order itself changes."""

import frappe
from frappe import _
from frappe.utils import flt

from outpost_ops.batch_ops.doctype.production_batch_assignment.production_batch_assignment import (
	get_assigned_qty,
)


def on_cancel(doc, method=None):
	"""Release every reservation that never turned into stock.

	ERPNext already refuses to cancel a Work Order whose Stock Entries are still
	submitted, so anything we find here is a reservation that only ever existed as
	a batch number. Those get cancelled with the Work Order; the batches are
	disabled rather than deleted, because labels may already be printed.
	"""
	assignments = frappe.get_all(
		"Production Batch Assignment",
		filters={"work_order": doc.name, "docstatus": 1},
		fields=["name", "produced_qty", "batch"],
	)

	blocked = [row for row in assignments if flt(row.produced_qty) > 0]
	if blocked:
		frappe.throw(
			_("Batches {0} of this Work Order already carry produced stock.").format(
				frappe.bold(", ".join(row.batch for row in blocked))
			)
			+ "<br>"
			+ _("Cancel the Manufacture Stock Entries first."),
			title=_("Produced Batches Exist"),
		)

	for row in assignments:
		assignment = frappe.get_doc("Production Batch Assignment", row.name)
		assignment.flags.ignore_permissions = True
		assignment.cancel()

	if assignments:
		frappe.msgprint(
			_("Released {0} reserved batch(es) along with this Work Order.").format(len(assignments)),
			alert=True,
		)


def on_update_after_submit(doc, method=None):
	"""A Work Order quantity may be edited after submit -- it must never drop below
	what has already been reserved in batches."""
	if not doc.has_value_changed("qty"):
		return

	assigned = get_assigned_qty(doc.name)
	if assigned > flt(doc.qty):
		frappe.throw(
			_(
				"{0} is already reserved across batch assignments, so the quantity cannot be reduced to {1}."
			).format(frappe.bold(assigned), frappe.bold(flt(doc.qty)))
			+ "<br>"
			+ _("Cancel a Production Batch Assignment first."),
			title=_("Quantity Below Reserved Batches"),
		)
