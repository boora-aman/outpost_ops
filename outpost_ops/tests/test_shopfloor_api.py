# Copyright (c) 2026, Aman Boora and contributors
# For license information, please see license.txt
"""The shop-floor REST API.

Tested through the whitelisted endpoints -- the same entry points the standalone
React app calls -- rather than through internal helpers, so what passes here is
what the tablet actually gets.
"""

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import flt

from outpost_ops.batch_ops.api import assign_batch
from outpost_ops.shopfloor.api import (
	complete_production,
	get_session_context,
	get_work_order,
	get_work_orders,
	record_production,
	start_production,
)
from outpost_ops.tests.utils import (
	TEST_COMPANY,
	ensure_default_numbering_rule,
	ensure_test_stock,
	make_work_order,
)


class TestShopfloorAPI(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		ensure_default_numbering_rule()
		ensure_test_stock()
		ensure_rejection_reasons()
		frappe.db.commit()

	def setUp(self):
		frappe.set_user("Administrator")
		self.work_order = make_work_order(qty=1000)

	def tearDown(self):
		frappe.set_user("Administrator")

	# ------------------------------------------------------------------
	# reads
	# ------------------------------------------------------------------
	def test_work_order_list_carries_everything_the_screen_shows(self):
		# Searched rather than taken from page 1: the list is paginated, so relying
		# on position would make this test depend on how much data exists.
		result = get_work_orders(company=TEST_COMPANY, search=self.work_order)

		row = next((r for r in result["work_orders"] if r["name"] == self.work_order), None)
		self.assertIsNotNone(row, "the new Work Order is missing from the list")

		for field in (
			"production_item",
			"item_name",
			"bom_no",
			"qty",
			"produced_qty",
			"pending_qty",
			"assigned_qty",
			"unassigned_qty",
			"status",
			"material_ok",
		):
			self.assertIn(field, row)

		self.assertEqual(flt(row["pending_qty"]), 1000)
		self.assertTrue(row["material_ok"], "demo stock should cover this Work Order")

	def test_work_order_detail_is_one_round_trip(self):
		assign_batch(work_order=self.work_order, qty=400)

		detail = get_work_order(self.work_order)

		self.assertEqual(detail["work_order"]["name"], self.work_order)
		self.assertTrue(detail["materials"], "material availability panel is empty")
		self.assertEqual(len(detail["batches"]), 1)
		self.assertTrue(detail["rejection_reasons"])
		self.assertTrue(detail["can_record"])

		material = detail["materials"][0]
		for field in ("required_qty", "available_qty", "shortage_qty", "is_available", "warehouse"):
			self.assertIn(field, material)

	def test_session_context_reports_capabilities(self):
		context = get_session_context()

		self.assertEqual(context["user"], "Administrator")
		self.assertTrue(context["companies"])
		self.assertEqual(context["realtime_event"], "outpost_shopfloor_update")

	# ------------------------------------------------------------------
	# production
	# ------------------------------------------------------------------
	def test_start_production_stamps_the_start_time(self):
		"""These Work Orders skip transfer, so starting is a timestamp only."""
		result = start_production(self.work_order)

		self.assertIsNone(result["material_transfer"])
		self.assertTrue(frappe.db.get_value("Work Order", self.work_order, "actual_start_date"))

	def test_record_production_creates_a_standard_stock_entry(self):
		"""The API must orchestrate ERPNext, not shadow it."""
		assign_batch(work_order=self.work_order, qty=400)

		result = record_production(work_order=self.work_order, qty=400)

		entry = frappe.get_doc("Stock Entry", result["stock_entry"])
		self.assertEqual(entry.doctype, "Stock Entry")
		self.assertEqual(entry.purpose, "Manufacture")
		self.assertEqual(entry.docstatus, 1)
		self.assertEqual(entry.work_order, self.work_order)

		# Real ledger movement, not a status flag.
		self.assertTrue(frappe.db.exists("Stock Ledger Entry", {"voucher_no": entry.name, "is_cancelled": 0}))
		self.assertEqual(flt(frappe.db.get_value("Work Order", self.work_order, "produced_qty")), 400)

	def test_recorded_production_uses_the_reserved_batch(self):
		reservation = assign_batch(work_order=self.work_order, qty=400)

		result = record_production(work_order=self.work_order, qty=400)

		self.assertEqual(result["batch"], reservation["batch"])
		log = frappe.get_doc("Shop Floor Production Entry", result["production_entry"])
		self.assertEqual(log.batch, reservation["batch"])
		self.assertEqual(log.production_batch_assignment, reservation["name"])

	def test_rejected_quantity_is_booked_as_process_loss(self):
		"""400 run, 20 rejected: 380 into stock, raw material consumed for 400."""
		assign_batch(work_order=self.work_order, qty=400)

		result = record_production(
			work_order=self.work_order,
			qty=400,
			rejected_qty=20,
			rejection_reason="Label Misprint",
			remarks="Label roll misaligned on line 2",
		)

		self.assertEqual(flt(result["accepted_qty"]), 380)
		self.assertEqual(flt(result["rejected_qty"]), 20)

		entry = frappe.get_doc("Stock Entry", result["stock_entry"])
		self.assertEqual(flt(entry.fg_completed_qty), 400)
		self.assertEqual(flt(entry.process_loss_qty), 20)

		fg_rows = [r for r in entry.items if r.t_warehouse and not r.s_warehouse]
		self.assertEqual(flt(fg_rows[0].qty), 380, "only accepted units may enter stock")

		# Raw material was consumed for the full attempted quantity.
		pulp = next(r for r in entry.items if r.item_code == "RM-PULP")
		self.assertEqual(flt(pulp.qty), 400 * 0.3)

		work_order = frappe.get_doc("Work Order", self.work_order)
		self.assertEqual(flt(work_order.produced_qty), 380)
		self.assertEqual(flt(work_order.process_loss_qty), 20)

		log = frappe.get_doc("Shop Floor Production Entry", result["production_entry"])
		self.assertEqual(log.rejection_reason, "Label Misprint")
		self.assertEqual(log.remarks, "Label roll misaligned on line 2")
		self.assertEqual(log.operator, "Administrator")

	def test_rejection_without_a_reason_is_refused(self):
		assign_batch(work_order=self.work_order, qty=400)

		with self.assertRaises(frappe.ValidationError) as caught:
			record_production(work_order=self.work_order, qty=400, rejected_qty=20)

		self.assertIn("rejection reason is required", frappe.utils.strip_html(str(caught.exception)))

	def test_unknown_rejection_reason_is_refused(self):
		"""The reason list is a master, so a client cannot invent values."""
		assign_batch(work_order=self.work_order, qty=400)

		with self.assertRaises(frappe.ValidationError):
			record_production(
				work_order=self.work_order, qty=400, rejected_qty=20, rejection_reason="Because"
			)

	def test_rejected_more_than_produced_is_refused(self):
		assign_batch(work_order=self.work_order, qty=400)

		with self.assertRaises(frappe.ValidationError) as caught:
			record_production(work_order=self.work_order, qty=100, rejected_qty=200, rejection_reason="Other")

		self.assertIn("cannot exceed", frappe.utils.strip_html(str(caught.exception)))

	def test_production_beyond_work_order_quantity_is_refused(self):
		assign_batch(work_order=self.work_order, qty=1000)
		record_production(work_order=self.work_order, qty=1000)

		with self.assertRaises(frappe.ValidationError) as caught:
			record_production(work_order=self.work_order, qty=50)

		self.assertIn("remain on Work Order", frappe.utils.strip_html(str(caught.exception)))

	def test_multiple_runs_accumulate_across_batches(self):
		"""Partial production: three shifts, three batches, one Work Order."""
		first = assign_batch(work_order=self.work_order, qty=400)
		second = assign_batch(work_order=self.work_order, qty=350)

		record_production(work_order=self.work_order, qty=400, batch=first["batch"])
		record_production(work_order=self.work_order, qty=350, batch=second["batch"])

		detail = get_work_order(self.work_order)
		self.assertEqual(flt(detail["work_order"]["produced_qty"]), 750)
		self.assertEqual(flt(detail["work_order"]["pending_qty"]), 250)
		self.assertEqual(len(detail["production_log"]), 2)

	def test_complete_production_refuses_a_half_finished_work_order(self):
		"""A shop-floor button must not be able to declare an unfinished run done."""
		assign_batch(work_order=self.work_order, qty=400)
		record_production(work_order=self.work_order, qty=400)

		with self.assertRaises(frappe.ValidationError) as caught:
			complete_production(self.work_order)

		self.assertIn("still pending", frappe.utils.strip_html(str(caught.exception)))

	def test_complete_production_closes_a_finished_work_order(self):
		assign_batch(work_order=self.work_order, qty=1000)
		record_production(work_order=self.work_order, qty=1000, rejected_qty=50, rejection_reason="Other")

		result = complete_production(self.work_order)

		self.assertTrue(frappe.db.get_value("Work Order", self.work_order, "actual_end_date"))
		self.assertEqual(result["work_order"]["status"], "Completed")

	def test_cancelling_the_stock_entry_flags_the_log(self):
		"""History is flagged, never deleted."""
		assign_batch(work_order=self.work_order, qty=400)
		result = record_production(work_order=self.work_order, qty=400)

		frappe.get_doc("Stock Entry", result["stock_entry"]).cancel()

		log = frappe.get_doc("Shop Floor Production Entry", result["production_entry"])
		self.assertEqual(log.stock_entry_cancelled, 1)
		self.assertTrue(frappe.db.exists("Shop Floor Production Entry", log.name))

	def test_production_without_a_reserved_batch_is_refused(self):
		"""The batch-before-production rule holds through the API too."""
		with self.assertRaises(frappe.ValidationError) as caught:
			record_production(work_order=self.work_order, qty=100)

		self.assertIn("No batch has been reserved", frappe.utils.strip_html(str(caught.exception)))


def ensure_rejection_reasons():
	from outpost_ops.install import create_rejection_reasons

	create_rejection_reasons()
