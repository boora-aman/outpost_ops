# Copyright (c) 2026, Aman Boora and contributors
# For license information, please see license.txt
"""Functional tests for the pre-production batch flow and its edge cases.

These run inside the normal per-test transaction (no threads), so everything is
rolled back automatically.
"""

import frappe
from erpnext.manufacturing.doctype.work_order.work_order import make_stock_entry
from erpnext.stock.doctype.batch.batch import get_batch_qty
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_days, flt, nowdate

from outpost_ops.batch_ops.doctype.production_batch_assignment.production_batch_assignment import (
	get_assigned_qty,
)
from outpost_ops.tests.utils import (
	ensure_default_numbering_rule,
	ensure_test_stock,
	make_assignment,
	make_work_order,
)


class TestBatchAssignment(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		ensure_default_numbering_rule()
		ensure_test_stock()
		frappe.db.commit()

	def setUp(self):
		self.work_order = make_work_order(qty=1000)

	# ------------------------------------------------------------------
	# reservation
	# ------------------------------------------------------------------
	def test_batch_exists_before_production_with_expiry_from_shelf_life(self):
		"""The whole point of the module: a printable batch number before any stock."""
		assignment = make_assignment(self.work_order, 400)

		self.assertTrue(assignment.batch, "no batch was reserved")
		self.assertEqual(assignment.status, "Assigned")

		batch = frappe.get_doc("Batch", assignment.batch)
		shelf_life = frappe.db.get_value("Item", assignment.production_item, "shelf_life_in_days")

		self.assertEqual(batch.manufacturing_date, frappe.utils.getdate(nowdate()))
		self.assertEqual(batch.expiry_date, frappe.utils.getdate(add_days(nowdate(), shelf_life)))
		self.assertEqual(batch.custom_company, assignment.company)
		self.assertEqual(batch.custom_work_order, self.work_order)
		self.assertEqual(batch.custom_batch_state, "Provisional")

		# Reserved, but not stock: nothing may be sold out of it yet.
		self.assertEqual(get_batch_qty(batch_no=batch.name, item_code=assignment.production_item), [])

	def make_rule(self, batch_prefix: str | None = None, **values):
		"""Create a numbering rule, replacing any leftover of the same name.

		Defensive on purpose: ERPNext commits while posting the stock ledger, so a
		test that fails midway can leave a committed rule behind. Without this the
		*next* run fails on a duplicate key and, worse, the stray rule would
		outrank the default one for every other test.

		``batch_prefix`` also clears batches that a previous run minted from this
		format -- otherwise a restarted counter collides with them and the rule
		legitimately (but unhelpfully) refuses to issue anything.
		"""
		title = values["title"]
		if batch_prefix:
			self.drop_batches(batch_prefix)
			self.addCleanup(self.drop_batches, batch_prefix)

		if frappe.db.exists("Batch Numbering Setting", title):
			for counter in frappe.get_all(
				"Batch Number Counter", filters={"numbering_setting": title}, pluck="name"
			):
				frappe.delete_doc("Batch Number Counter", counter, force=True, ignore_permissions=True)
			frappe.delete_doc("Batch Numbering Setting", title, force=True, ignore_permissions=True)

		rule = frappe.get_doc({"doctype": "Batch Numbering Setting", **values})
		# Frappe fills any field literally named `company` from the session default;
		# `restrict_to_company` is deliberately named otherwise, but stay explicit.
		rule.restrict_to_company = None
		self.addCleanup(self.drop_rule, title)
		return rule

	def drop_batches(self, prefix: str):
		"""Remove batches minted from a test-only format."""
		for name in frappe.get_all("Batch", filters={"name": ("like", f"{prefix}%")}, pluck="name"):
			try:
				frappe.delete_doc("Batch", name, force=True, ignore_permissions=True)
			except frappe.LinkExistsError:
				pass

	def drop_rule(self, title: str):
		if not frappe.db.exists("Batch Numbering Setting", title):
			return
		for counter in frappe.get_all(
			"Batch Number Counter", filters={"numbering_setting": title}, pluck="name"
		):
			frappe.delete_doc("Batch Number Counter", counter, force=True, ignore_permissions=True)
		frappe.delete_doc("Batch Numbering Setting", title, force=True, ignore_permissions=True)

	def test_batch_number_follows_the_configured_format(self):
		"""Numbering is configuration, not code."""
		rule = self.make_rule(
			batch_prefix="TESTFMT/",
			**{
				"title": "Test Daily Rule",
				"enabled": 1,
				"priority": 50,
				"applies_to": "Item",
				"item": "FG-JUICE-1L",
				"batch_format": "TESTFMT/{YYYY}{MM}{DD}/{###}",
				"reset_counter_on": "Daily",
				"start_from": 1,
			},
		)
		rule.insert()

		assignment = make_assignment(self.work_order, 100)

		expected_prefix = "TESTFMT/" + nowdate().replace("-", "") + "/"
		self.assertTrue(
			assignment.batch.startswith(expected_prefix),
			f"{assignment.batch} does not follow {rule.batch_format}",
		)
		self.assertEqual(assignment.numbering_setting, rule.name)
		# 3 '#' means 3 digits.
		self.assertEqual(len(assignment.batch.split("/")[-1]), 3)

	def test_reset_that_would_duplicate_numbers_is_rejected(self):
		"""A daily reset without date tokens would re-issue yesterday's numbers."""
		rule = self.make_rule(
			title="Test Unsafe Reset",
			applies_to="All Items",
			batch_format="B-{####}",
			reset_counter_on="Daily",
		)
		self.assertRaises(frappe.ValidationError, rule.insert)

	def test_format_without_serial_token_is_rejected(self):
		rule = self.make_rule(
			title="Test No Serial",
			applies_to="All Items",
			batch_format="JUICE-{YYYY}",
			reset_counter_on="Never",
		)
		self.assertRaises(frappe.ValidationError, rule.insert)

	# ------------------------------------------------------------------
	# production
	# ------------------------------------------------------------------
	def make_manufacture_entry(self, qty, batch_no=None, submit=True):
		entry = frappe.get_doc(make_stock_entry(self.work_order, "Manufacture", qty))
		if batch_no:
			for row in entry.items:
				if row.t_warehouse and not row.s_warehouse:
					row.batch_no = batch_no
					row.use_serial_batch_fields = 1
		entry.insert()
		if submit:
			entry.submit()
		return entry

	def test_manufacture_uses_the_reserved_batch(self):
		"""ERPNext must not mint its own batch when one is already reserved."""
		assignment = make_assignment(self.work_order, 400)

		entry = self.make_manufacture_entry(400)

		fg_rows = [row for row in entry.items if row.t_warehouse and not row.s_warehouse]
		self.assertEqual(len(fg_rows), 1)
		self.assertEqual(
			fg_rows[0].batch_no,
			assignment.batch,
			"the Manufacture entry did not use the reserved batch",
		)

		assignment.reload()
		self.assertEqual(flt(assignment.produced_qty), 400)
		self.assertEqual(assignment.status, "Produced")

		# Now -- and only now -- the batch carries stock.
		batch = frappe.get_doc("Batch", assignment.batch)
		self.assertEqual(batch.custom_batch_state, "Produced")
		qty_rows = get_batch_qty(batch_no=batch.name, item_code=assignment.production_item)
		self.assertEqual(flt(sum(row.get("qty") for row in qty_rows)), 400)

	def test_partial_production_marks_assignment_partially_produced(self):
		assignment = make_assignment(self.work_order, 400)

		self.make_manufacture_entry(150)

		assignment.reload()
		self.assertEqual(flt(assignment.produced_qty), 150)
		self.assertEqual(assignment.status, "Partially Produced")

	def test_production_beyond_reserved_batch_quantity_is_blocked(self):
		"""400 reserved, 500 attempted -- the batch cannot absorb it."""
		assignment = make_assignment(self.work_order, 400)

		with self.assertRaises(frappe.ValidationError) as caught:
			self.make_manufacture_entry(500, batch_no=assignment.batch)

		self.assertIn("only", frappe.utils.strip_html(str(caught.exception)))

	def test_batch_from_another_work_order_is_rejected(self):
		"""A batch belongs to the Work Order that reserved it."""
		make_assignment(self.work_order, 400)

		other_work_order = make_work_order(qty=500)
		foreign = make_assignment(other_work_order, 200)

		with self.assertRaises(frappe.ValidationError) as caught:
			self.make_manufacture_entry(200, batch_no=foreign.batch)

		self.assertIn("not reserved for Work Order", frappe.utils.strip_html(str(caught.exception)))

	def test_manufacture_without_any_reservation_is_blocked(self):
		"""Enforcement is the default: no reservation, no production."""
		with self.assertRaises(frappe.ValidationError) as caught:
			self.make_manufacture_entry(100)

		self.assertIn("No batch has been reserved", frappe.utils.strip_html(str(caught.exception)))

	def test_cancelling_production_returns_the_batch_to_provisional(self):
		assignment = make_assignment(self.work_order, 400)
		entry = self.make_manufacture_entry(400)

		assignment.reload()
		self.assertEqual(assignment.status, "Produced")

		entry.cancel()

		assignment.reload()
		self.assertEqual(flt(assignment.produced_qty), 0)
		self.assertEqual(assignment.status, "Assigned")
		self.assertEqual(frappe.db.get_value("Batch", assignment.batch, "custom_batch_state"), "Provisional")

	# ------------------------------------------------------------------
	# cancellation edge cases
	# ------------------------------------------------------------------
	def test_unused_assignment_can_be_cancelled_and_batch_is_disabled_not_deleted(self):
		"""Labels may already be printed, so the number must remain traceable."""
		assignment = make_assignment(self.work_order, 400)
		batch_name = assignment.batch

		assignment.cancel()

		self.assertEqual(assignment.status, "Cancelled")
		self.assertTrue(frappe.db.exists("Batch", batch_name), "batch must not be deleted")
		batch = frappe.get_doc("Batch", batch_name)
		self.assertEqual(batch.disabled, 1)
		self.assertEqual(batch.custom_batch_state, "Cancelled")

		# The quantity goes back to the pool.
		self.assertEqual(get_assigned_qty(self.work_order), 0)

	def test_assignment_with_production_cannot_be_cancelled(self):
		assignment = make_assignment(self.work_order, 400)
		self.make_manufacture_entry(400)
		assignment.reload()

		with self.assertRaises(frappe.ValidationError) as caught:
			assignment.cancel()

		self.assertIn("already been produced", frappe.utils.strip_html(str(caught.exception)))

	def test_cancelled_batch_cannot_be_used_again(self):
		assignment = make_assignment(self.work_order, 400)
		batch_name = assignment.batch
		assignment.cancel()

		second = make_assignment(self.work_order, 400)
		with self.assertRaises(frappe.ValidationError) as caught:
			self.make_manufacture_entry(400, batch_no=batch_name)

		# ERPNext's own "batch is disabled" check may fire before ours; either
		# refusal is acceptable, as long as the released batch cannot be reused.
		message = frappe.utils.strip_html(str(caught.exception))
		self.assertTrue(
			any(phrase in message for phrase in ("released", "not reserved", "disabled")),
			f"unexpected message: {message}",
		)
		self.assertTrue(second.batch)

	def test_work_order_cancellation_releases_unused_reservations(self):
		assignment = make_assignment(self.work_order, 400)

		work_order = frappe.get_doc("Work Order", self.work_order)
		work_order.cancel()

		assignment.reload()
		self.assertEqual(assignment.docstatus, 2)
		self.assertEqual(assignment.status, "Cancelled")
		self.assertEqual(frappe.db.get_value("Batch", assignment.batch, "disabled"), 1)

	def test_work_order_quantity_cannot_drop_below_reserved(self):
		"""Reducing a Work Order below what batches already promise must be refused.

		ERPNext refuses a post-submit quantity change on its own, so that guard is
		asserted first. Our hook is then exercised directly, because it is what
		protects flows that *do* update the quantity after submit (ERPNext's own
		"Update Quantity" path, or a site that makes the field editable).
		"""
		from outpost_ops.batch_ops.events.work_order import on_update_after_submit

		make_assignment(self.work_order, 800)

		work_order = frappe.get_doc("Work Order", self.work_order)
		work_order.qty = 500
		self.assertRaises(frappe.ValidationError, work_order.save)
		self.assertEqual(flt(frappe.db.get_value("Work Order", self.work_order, "qty")), 1000)

		with self.assertRaises(frappe.ValidationError) as caught:
			on_update_after_submit(work_order)

		self.assertIn("already reserved", frappe.utils.strip_html(str(caught.exception)))

	def test_draft_assignment_reserves_nothing(self):
		"""Only submitted reservations count -- a forgotten draft must not block others."""
		make_assignment(self.work_order, 900, submit=False)
		self.assertEqual(get_assigned_qty(self.work_order), 0)

		assignment = make_assignment(self.work_order, 1000)
		self.assertTrue(assignment.batch)

	def test_assignment_against_unsubmitted_work_order_is_rejected(self):
		draft_work_order = make_work_order(qty=100, submit=False)

		with self.assertRaises(frappe.ValidationError) as caught:
			make_assignment(draft_work_order, 50)

		self.assertIn("still a draft", frappe.utils.strip_html(str(caught.exception)))

	def test_zero_or_negative_quantity_is_rejected(self):
		with self.assertRaises(frappe.ValidationError):
			make_assignment(self.work_order, 0)
