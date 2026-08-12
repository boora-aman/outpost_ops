# Copyright (c) 2026, Aman Boora and contributors
# For license information, please see license.txt
"""Batch assignment API.

This is the entry point a shop-floor client uses, and the same one the
concurrency tests drive -- deliberately, so the tests exercise the code path real
users take, retry behaviour included.
"""

import frappe
from frappe import _
from frappe.utils import flt, nowdate

from outpost_ops.utils.concurrency import retry_on_lock_conflict


@frappe.whitelist()
def assign_batch(
	work_order: str,
	qty: float,
	manufacturing_date: str | None = None,
	operator: str | None = None,
	remarks: str | None = None,
) -> dict:
	"""Reserve a batch number for part of a Work Order, before production.

	Returns the batch number immediately so it can be printed on the label.
	"""
	return retry_on_lock_conflict(
		_assign_batch,
		work_order=work_order,
		qty=qty,
		manufacturing_date=manufacturing_date,
		operator=operator,
		remarks=remarks,
	)


def _assign_batch(
	work_order: str,
	qty: float,
	manufacturing_date: str | None = None,
	operator: str | None = None,
	remarks: str | None = None,
) -> dict:
	"""One attempt. Builds the document from scratch so a retry starts clean."""
	if not frappe.db.exists("Work Order", work_order):
		frappe.throw(_("Work Order {0} not found.").format(work_order), frappe.DoesNotExistError)

	# Permission is checked against the real doctype, so a REST caller is held to
	# exactly the same rules as a Desk user.
	frappe.has_permission("Production Batch Assignment", ptype="create", throw=True)

	doc = frappe.get_doc(
		{
			"doctype": "Production Batch Assignment",
			"work_order": work_order,
			"qty": flt(qty),
			"manufacturing_date": manufacturing_date or nowdate(),
			"operator": operator or frappe.session.user,
			"remarks": remarks,
		}
	)
	doc.insert()
	doc.submit()

	return {
		"name": doc.name,
		"batch": doc.batch,
		"qty": flt(doc.qty),
		"work_order": doc.work_order,
		"item_code": doc.production_item,
		"item_name": doc.item_name,
		"company": doc.company,
		"manufacturing_date": str(doc.manufacturing_date),
		"expiry_date": str(doc.expiry_date) if doc.expiry_date else None,
		"status": doc.status,
		"remaining_to_assign": flt(doc.remaining_qty),
	}


@frappe.whitelist()
def get_work_order_batches(work_order: str) -> list[dict]:
	"""Every batch reserved against a Work Order, for the label screen."""
	from outpost_ops.batch_ops.doctype.production_batch_assignment.production_batch_assignment import (
		get_open_assignments,
	)

	frappe.has_permission("Production Batch Assignment", ptype="read", throw=True)
	return get_open_assignments(work_order)
