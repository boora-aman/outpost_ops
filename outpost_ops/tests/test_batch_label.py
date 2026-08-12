# Copyright (c) 2026, Aman Boora and contributors
# For license information, please see license.txt
"""The batch label -- the deliverable the pre-production flow exists to enable."""

import frappe
from frappe.tests.utils import FrappeTestCase

from outpost_ops.batch_ops.label import batch_qr_svg, build_qr_payload, get_batch_label_context
from outpost_ops.tests.utils import (
	ensure_default_numbering_rule,
	ensure_test_stock,
	make_assignment,
	make_work_order,
)

REQUIRED_ON_LABEL = (
	"item_code",
	"item_name",
	"batch",
	"manufacturing_date",
	"expiry_date",
	"qty",
	"work_order",
	"company",
)


class TestBatchLabel(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		ensure_default_numbering_rule()
		ensure_test_stock()
		frappe.db.commit()

	def setUp(self):
		frappe.set_user("Administrator")
		self.work_order = make_work_order(qty=500)
		self.assignment = make_assignment(self.work_order, 250)

	def tearDown(self):
		frappe.set_user("Administrator")

	def test_label_carries_every_required_field(self):
		"""The assignment lists exactly what a compliant label must show."""
		context = get_batch_label_context(self.assignment.name)

		for field in REQUIRED_ON_LABEL:
			self.assertTrue(context.get(field), f"label is missing {field}")

	def test_label_is_printable_before_any_production(self):
		"""Nothing has been manufactured yet -- that is the entire requirement."""
		self.assertEqual(self.assignment.produced_qty, 0)

		context = get_batch_label_context(self.assignment.name)
		self.assertEqual(context["batch"], self.assignment.batch)
		self.assertEqual(context["status"], "Assigned")

	def test_qr_encodes_the_traceability_payload(self):
		context = get_batch_label_context(self.assignment.name)
		payload = build_qr_payload(context)

		self.assertIn(self.assignment.batch, payload)
		self.assertIn(self.work_order, payload)
		self.assertIn(self.assignment.production_item, payload)

	def test_qr_renders_as_vector_svg(self):
		"""SVG, so the code stays sharp on a thermal label and in the PDF."""
		svg = batch_qr_svg("BATCH:TEST-0001")

		self.assertIn("<svg", svg)
		self.assertIn("<path", svg)
		self.assertNotIn("<?xml", svg, "XML prolog must be stripped for inline embedding")

	def test_print_format_renders(self):
		"""Render the real Jinja format, not a hand-built string."""
		from frappe.www.printview import get_html_and_style

		result = get_html_and_style(
			doc=frappe.get_doc("Production Batch Assignment", self.assignment.name).as_json(),
			print_format="Batch Label",
			no_letterhead=1,
		)

		html = result["html"]
		self.assertIn(self.assignment.batch, html)
		self.assertIn("<svg", html)

	def test_label_respects_company_isolation(self):
		"""Label data is a read of the assignment, so the same rules apply."""
		from outpost_ops.tests.test_company_isolation import MOONLIGHT_USER, ensure_scoped_users

		ensure_scoped_users()
		frappe.set_user(MOONLIGHT_USER)

		self.assertRaises(frappe.PermissionError, get_batch_label_context, self.assignment.name)
