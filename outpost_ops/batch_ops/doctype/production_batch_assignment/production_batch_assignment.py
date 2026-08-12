# Copyright (c) 2026, Aman Boora and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.query_builder.functions import Sum
from frappe.utils import add_days, flt, getdate

from outpost_ops.batch_ops.batch_number import issue_batch_id

# Work Order states that may no longer receive a fresh batch reservation.
BLOCKED_WO_STATUS = ("Stopped", "Closed", "Cancelled")


class ProductionBatchAssignment(Document):
	# ------------------------------------------------------------------
	# validation
	# ------------------------------------------------------------------
	def validate(self):
		self.validate_work_order()
		self.validate_item_is_batched()
		self.validate_qty()
		self.set_expiry_date()
		self.set_allocation_preview()

		if self.docstatus == 0:
			self.status = "Draft"

	def validate_work_order(self):
		wo = frappe.db.get_value(
			"Work Order",
			self.work_order,
			["docstatus", "status", "company", "production_item", "qty", "produced_qty"],
			as_dict=True,
		)
		if not wo:
			frappe.throw(_("Work Order {0} does not exist.").format(self.work_order))

		if wo.docstatus == 0:
			frappe.throw(
				_("Work Order {0} is still a draft. Submit it before reserving a batch.").format(
					frappe.bold(self.work_order)
				)
			)
		if wo.docstatus == 2 or wo.status in BLOCKED_WO_STATUS:
			frappe.throw(
				_("Work Order {0} is {1}. No new batch can be reserved against it.").format(
					frappe.bold(self.work_order), frappe.bold(_(wo.status))
				)
			)

		# Company is never taken from the user -- it follows the Work Order, which
		# is what keeps batches inside one company's books.
		self.company = wo.company
		self.production_item = wo.production_item
		self.wo_qty = wo.qty

	def validate_item_is_batched(self):
		has_batch_no, shelf_life = frappe.db.get_value(
			"Item", self.production_item, ["has_batch_no", "shelf_life_in_days"]
		)
		if not has_batch_no:
			frappe.throw(
				_("Item {0} is not batch-tracked. Enable {1} on the Item first.").format(
					frappe.bold(self.production_item), frappe.bold(_("Has Batch No"))
				)
			)
		self.shelf_life_in_days = shelf_life

	def validate_qty(self):
		if flt(self.qty) <= 0:
			frappe.throw(_("Batch Quantity must be greater than zero."))

	def set_expiry_date(self):
		"""Preview of the expiry. The Batch itself recomputes this on save, so the
		two can never drift -- ERPNext remains the authority."""
		if self.shelf_life_in_days and self.manufacturing_date:
			self.expiry_date = add_days(getdate(self.manufacturing_date), self.shelf_life_in_days)
		elif not self.batch:
			self.expiry_date = None

	def set_allocation_preview(self):
		"""Informational only. The binding check happens under lock on submit."""
		assigned = get_assigned_qty(self.work_order, exclude=self.name)
		self.previously_assigned_qty = assigned
		self.remaining_qty = flt(self.wo_qty) - assigned - flt(self.qty)

	# ------------------------------------------------------------------
	# submit / cancel
	# ------------------------------------------------------------------
	def before_submit(self):
		"""Reserve quantity and mint the batch number atomically.

		Everything below happens inside the request's transaction while two row
		locks are held, in this order -- Work Order first, then the numbering
		counter. The fixed order is what prevents two concurrent assignments
		from deadlocking on each other.
		"""
		self.reserve_qty_against_work_order()
		self.create_batch()
		self.status = "Assigned"

	def reserve_qty_against_work_order(self):
		# Lock 1: the Work Order row. Any other transaction reserving against the
		# same Work Order now waits here until we commit, so the sum it reads
		# afterwards includes our quantity.
		wo_qty = frappe.db.get_value("Work Order", self.work_order, "qty", for_update=True)

		already = get_assigned_qty(self.work_order, exclude=self.name)
		available = flt(wo_qty) - already

		if flt(self.qty) > available:
			frappe.throw(
				_("Work Order {0} has only {1} {2} left to assign ({3} of {4} already reserved).").format(
					frappe.bold(self.work_order),
					frappe.bold(flt(available)),
					self.stock_uom or "",
					flt(already),
					flt(wo_qty),
				)
				+ "<br>"
				+ _("Reduce Batch Quantity to {0} or less.").format(frappe.bold(flt(available))),
				title=_("Work Order Quantity Exceeded"),
			)

		self.wo_qty = flt(wo_qty)
		self.previously_assigned_qty = already
		self.remaining_qty = available - flt(self.qty)

	def create_batch(self):
		if self.batch:
			# Amended documents must not silently reuse a batch id.
			frappe.throw(_("A batch is already linked to this document."))

		# Lock 2: the numbering counter row, inside issue_batch_id().
		batch_id, numbering_setting = issue_batch_id(
			item_code=self.production_item,
			company=self.company,
			work_order=self.work_order,
			manufacturing_date=self.manufacturing_date,
		)

		batch = frappe.get_doc(
			{
				"doctype": "Batch",
				"batch_id": batch_id,
				"item": self.production_item,
				"manufacturing_date": self.manufacturing_date,
				"reference_doctype": "Work Order",
				"reference_name": self.work_order,
				"qty_to_produce": flt(self.qty),
				"description": _("Reserved by {0} before production").format(self.name),
				"custom_company": self.company,
				"custom_work_order": self.work_order,
				"custom_production_batch_assignment": self.name,
				# Provisional: the batch exists as a label, but carries no stock and
				# must not be selectable in outward transactions yet.
				"custom_batch_state": "Provisional",
			}
		)
		batch.insert(ignore_permissions=True)

		self.batch = batch.name
		self.numbering_setting = numbering_setting
		# Read expiry back from the Batch so the two documents cannot disagree.
		self.expiry_date = batch.expiry_date

	def on_cancel(self):
		self.validate_batch_not_consumed()
		self.release_batch()
		# on_cancel runs *after* the row has been written, so a plain assignment
		# would never reach the database. db_set writes it directly.
		self.db_set("status", "Cancelled", update_modified=True)

	def validate_batch_not_consumed(self):
		if not self.batch:
			return

		if flt(self.produced_qty) > 0:
			frappe.throw(
				_("{0} {1} has already been produced against batch {2}.").format(
					frappe.bold(flt(self.produced_qty)),
					self.stock_uom or "",
					frappe.bold(self.batch),
				)
				+ "<br>"
				+ _("Cancel the Manufacture Stock Entry first."),
				title=_("Batch Already Produced"),
			)

		if has_stock_ledger_entries(self.batch):
			frappe.throw(
				_("Batch {0} already appears in stock transactions and cannot be released.").format(
					frappe.bold(self.batch)
				),
				title=_("Batch In Use"),
			)

	def release_batch(self):
		"""Disable the batch instead of deleting it.

		A label may already have been printed and stuck onto a bottle, so the
		number must stay traceable forever. Disabling keeps it out of every
		transaction while preserving the audit trail.
		"""
		if not self.batch:
			return

		frappe.db.set_value(
			"Batch",
			self.batch,
			{"disabled": 1, "custom_batch_state": "Cancelled", "qty_to_produce": 0},
			update_modified=True,
		)

	# ------------------------------------------------------------------
	# called by the Stock Entry hooks
	# ------------------------------------------------------------------
	def update_produced_qty(self):
		"""Recompute produced qty from submitted Manufacture Stock Entries."""
		produced = get_produced_qty_for_batch(self.batch, self.work_order)
		status = self.status

		if produced <= 0:
			status = "Assigned"
		elif produced < flt(self.qty):
			status = "Partially Produced"
		else:
			status = "Produced"

		self.db_set({"produced_qty": produced, "status": status}, update_modified=True)

		# A batch stops being provisional the moment real stock exists against it.
		frappe.db.set_value(
			"Batch",
			self.batch,
			"custom_batch_state",
			"Produced" if produced > 0 else "Provisional",
			update_modified=False,
		)


# ----------------------------------------------------------------------
# module helpers
# ----------------------------------------------------------------------
def get_assigned_qty(work_order: str, exclude: str | None = None) -> float:
	"""Total quantity reserved by submitted assignments on a Work Order.

	Only ``docstatus = 1`` counts: drafts reserve nothing and cancelled documents
	have released their reservation.
	"""
	table = frappe.qb.DocType("Production Batch Assignment")
	query = (
		frappe.qb.from_(table)
		.select(Sum(table.qty))
		.where((table.work_order == work_order) & (table.docstatus == 1))
	)
	if exclude:
		query = query.where(table.name != exclude)

	return flt(query.run()[0][0])


def has_stock_ledger_entries(batch: str) -> bool:
	"""True if the batch has ever moved stock.

	v15 records batches inside a Serial and Batch Bundle, but every bundle that
	has been submitted also leaves a Stock Ledger Entry, so the ledger is the
	single reliable place to ask.
	"""
	if frappe.db.exists("Stock Ledger Entry", {"batch_no": batch, "is_cancelled": 0}):
		return True

	bundle_entry = frappe.qb.DocType("Serial and Batch Entry")
	bundle = frappe.qb.DocType("Serial and Batch Bundle")
	exists = (
		frappe.qb.from_(bundle_entry)
		.join(bundle)
		.on(bundle_entry.parent == bundle.name)
		.select(bundle.name)
		.where((bundle_entry.batch_no == batch) & (bundle.docstatus == 1) & (bundle.is_cancelled == 0))
		.limit(1)
		.run()
	)
	return bool(exists)


def get_produced_qty_for_batch(batch: str, work_order: str) -> float:
	"""Finished quantity received into stock for this batch.

	Two storage shapes have to be summed, because ERPNext v15 uses either:

	* the legacy ``Stock Ledger Entry.batch_no`` column, and
	* a ``Serial and Batch Bundle``, which is what a Manufacture entry actually
	  produces -- there ``sle.batch_no`` is NULL and the batch lives in the
	  bundle's ``entries`` table.

	Only inward movements from Stock Entries count: that is production. The two
	paths are mutually exclusive per ledger row, so there is no double counting.
	"""
	if not batch:
		return 0.0

	sle = frappe.qb.DocType("Stock Ledger Entry")
	legacy = (
		frappe.qb.from_(sle)
		.select(Sum(sle.actual_qty))
		.where(
			(sle.batch_no == batch)
			& (sle.is_cancelled == 0)
			& (sle.actual_qty > 0)
			& (sle.voucher_type == "Stock Entry")
			& (sle.serial_and_batch_bundle.isnull())
		)
		.run()
	)

	entry = frappe.qb.DocType("Serial and Batch Entry")
	bundle = frappe.qb.DocType("Serial and Batch Bundle")
	bundled = (
		frappe.qb.from_(entry)
		.join(bundle)
		.on(entry.parent == bundle.name)
		.select(Sum(entry.qty))
		.where(
			(entry.batch_no == batch)
			& (bundle.docstatus == 1)
			& (bundle.is_cancelled == 0)
			& (bundle.voucher_type == "Stock Entry")
			& (bundle.type_of_transaction == "Inward")
		)
		.run()
	)

	return flt(legacy[0][0]) + flt(bundled[0][0])


@frappe.whitelist()
def get_open_assignments(work_order: str) -> list[dict]:
	"""Assignments on a Work Order that still have quantity left to produce."""
	rows = frappe.get_all(
		"Production Batch Assignment",
		filters={"work_order": work_order, "docstatus": 1},
		fields=[
			"name",
			"batch",
			"qty",
			"produced_qty",
			"status",
			"manufacturing_date",
			"expiry_date",
			"company",
		],
		order_by="creation asc",
	)
	for row in rows:
		row["pending_qty"] = flt(row.qty) - flt(row.produced_qty)
	return rows
