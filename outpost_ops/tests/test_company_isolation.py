# Copyright (c) 2026, Aman Boora and contributors
# For license information, please see license.txt
"""Multi-company isolation for batches.

A batch created under Company A must not be visible or usable under Company B.
Standard ``Batch`` has no company field at all -- ERPNext separates companies at
the warehouse level -- so this is entirely our rule, and it is tested from the
angle an attacker would use: as a real logged-in user of the other company,
through the same functions the REST API calls.

``frappe.get_all`` is deliberately avoided for the read assertions: it runs with
``ignore_permissions=True`` and would report a false pass. ``frappe.get_list`` is
what ``/api/resource/<doctype>`` uses, so that is what gets tested.
"""

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import nowdate

from outpost_ops.tests.utils import (
	OTHER_COMPANY,
	OTHER_COMPANY_ABBR,
	TEST_COMPANY,
	TEST_COMPANY_ABBR,
	ensure_default_numbering_rule,
	ensure_test_stock,
	make_assignment,
	make_work_order,
)

SUNRISE_USER = "operator1@sunrise.test"
MOONLIGHT_USER = "operator@moonlight.test"


class TestCompanyIsolation(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		ensure_default_numbering_rule()
		ensure_test_stock()
		ensure_test_stock(OTHER_COMPANY, OTHER_COMPANY_ABBR)
		ensure_scoped_users()
		frappe.db.commit()

	def setUp(self):
		frappe.set_user("Administrator")
		self.sunrise_wo = make_work_order(qty=500, company=TEST_COMPANY, abbr=TEST_COMPANY_ABBR)
		self.sunrise_assignment = make_assignment(self.sunrise_wo, 100)
		self.sunrise_batch = self.sunrise_assignment.batch

	def tearDown(self):
		frappe.set_user("Administrator")

	# ------------------------------------------------------------------
	# reads
	# ------------------------------------------------------------------
	def test_batch_company_follows_the_work_order_not_the_user(self):
		"""The company is never taken from the session -- only from the Work Order."""
		moonlight_wo = make_work_order(qty=500, company=OTHER_COMPANY, abbr=OTHER_COMPANY_ABBR)
		moonlight_assignment = make_assignment(moonlight_wo, 100)

		self.assertEqual(frappe.db.get_value("Batch", self.sunrise_batch, "custom_company"), TEST_COMPANY)
		self.assertEqual(
			frappe.db.get_value("Batch", moonlight_assignment.batch, "custom_company"), OTHER_COMPANY
		)

	def test_other_company_cannot_list_the_batch(self):
		"""The filter lives in the SQL, so list view, report and REST all obey it."""
		frappe.set_user(MOONLIGHT_USER)

		visible = frappe.get_list(
			"Batch",
			filters={"name": self.sunrise_batch},
			fields=["name"],
			ignore_permissions=False,
		)
		self.assertEqual(visible, [], "a Sunrise batch was listed for a Moonlight user")

	def test_own_company_can_list_the_batch(self):
		"""The isolation rule must not lock users out of their own data."""
		frappe.set_user(SUNRISE_USER)

		visible = frappe.get_list(
			"Batch",
			filters={"name": self.sunrise_batch},
			fields=["name"],
			ignore_permissions=False,
		)
		self.assertEqual([row["name"] for row in visible], [self.sunrise_batch])

	def test_other_company_cannot_read_the_batch_by_name(self):
		"""Guessing the exact name must not work either.

		A query condition cannot help here -- fetching one document by name does
		not go through it -- which is why has_permission is implemented too.
		"""
		frappe.set_user(MOONLIGHT_USER)

		batch = frappe.get_doc("Batch", self.sunrise_batch)
		self.assertFalse(
			frappe.has_permission("Batch", doc=batch, ptype="read", user=MOONLIGHT_USER),
			"a Moonlight user was allowed to read a Sunrise batch document",
		)

	def test_other_company_cannot_list_the_assignment(self):
		frappe.set_user(MOONLIGHT_USER)

		visible = frappe.get_list(
			"Production Batch Assignment",
			filters={"name": self.sunrise_assignment.name},
			fields=["name"],
			ignore_permissions=False,
		)
		self.assertEqual(visible, [])

	# ------------------------------------------------------------------
	# writes
	# ------------------------------------------------------------------
	def test_other_company_cannot_use_the_batch_in_a_transaction(self):
		"""The decisive test: hidden UI is not security, so the write is refused.

		Receiving stock needs no prior quantity, so nothing but our own rule can be
		what rejects this -- which is the point.
		"""
		entry = frappe.get_doc(
			{
				"doctype": "Stock Entry",
				"stock_entry_type": "Material Receipt",
				"purpose": "Material Receipt",
				"company": OTHER_COMPANY,
				"posting_date": nowdate(),
				"items": [
					{
						"item_code": self.sunrise_assignment.production_item,
						"qty": 10,
						"t_warehouse": f"Stores - {OTHER_COMPANY_ABBR}",
						"basic_rate": 50,
						"batch_no": self.sunrise_batch,
						"use_serial_batch_fields": 1,
					}
				],
			}
		)

		with self.assertRaises(frappe.ValidationError) as caught:
			entry.insert()

		message = frappe.utils.strip_html(str(caught.exception))
		self.assertIn(TEST_COMPANY, message)
		self.assertIn("cannot be used", message)

	def test_own_company_can_use_the_batch_in_a_transaction(self):
		"""Same document, correct company: it must go through.

		Production is recorded first, because a batch that is still only a reserved
		label is refused for a separate reason -- that rule is covered in
		``test_batch_assignment``; here it would only get in the way.
		"""
		from erpnext.manufacturing.doctype.work_order.work_order import make_stock_entry

		production = frappe.get_doc(make_stock_entry(self.sunrise_wo, "Manufacture", 100))
		production.insert()
		production.submit()

		entry = frappe.get_doc(
			{
				"doctype": "Stock Entry",
				"stock_entry_type": "Material Receipt",
				"purpose": "Material Receipt",
				"company": TEST_COMPANY,
				"posting_date": nowdate(),
				"items": [
					{
						"item_code": self.sunrise_assignment.production_item,
						"qty": 10,
						"t_warehouse": f"Stores - {TEST_COMPANY_ABBR}",
						"basic_rate": 50,
						"batch_no": self.sunrise_batch,
						"use_serial_batch_fields": 1,
					}
				],
			}
		)
		entry.insert()  # must not raise
		self.assertTrue(entry.name)

	def test_isolation_survives_the_bundle_input_style(self):
		"""v15 can carry batches in a Serial and Batch Bundle instead of the field.

		The rule has to inspect both shapes, otherwise it is bypassed by switching
		input style.
		"""
		bundle = frappe.get_doc(
			{
				"doctype": "Serial and Batch Bundle",
				"company": OTHER_COMPANY,
				"item_code": self.sunrise_assignment.production_item,
				"warehouse": f"Stores - {OTHER_COMPANY_ABBR}",
				"has_batch_no": 1,
				"type_of_transaction": "Inward",
				"voucher_type": "Stock Entry",
				"entries": [{"batch_no": self.sunrise_batch, "qty": 5, "incoming_rate": 50}],
			}
		).insert(ignore_permissions=True)

		entry = frappe.get_doc(
			{
				"doctype": "Stock Entry",
				"stock_entry_type": "Material Receipt",
				"purpose": "Material Receipt",
				"company": OTHER_COMPANY,
				"posting_date": nowdate(),
				"items": [
					{
						"item_code": self.sunrise_assignment.production_item,
						"qty": 5,
						"t_warehouse": f"Stores - {OTHER_COMPANY_ABBR}",
						"basic_rate": 50,
						"serial_and_batch_bundle": bundle.name,
					}
				],
			}
		)

		with self.assertRaises(frappe.ValidationError) as caught:
			entry.insert()

		self.assertIn(TEST_COMPANY, frappe.utils.strip_html(str(caught.exception)))


def ensure_scoped_users():
	"""Two real users, each restricted to one company by a User Permission."""
	from outpost_ops.setup.demo_data import setup_users

	if not frappe.db.exists("User", MOONLIGHT_USER) or not frappe.db.exists("User", SUNRISE_USER):
		setup_users()

	for user, company in ((SUNRISE_USER, TEST_COMPANY), (MOONLIGHT_USER, OTHER_COMPANY)):
		if not frappe.db.exists("User Permission", {"user": user, "allow": "Company", "for_value": company}):
			frappe.get_doc(
				{
					"doctype": "User Permission",
					"user": user,
					"allow": "Company",
					"for_value": company,
					"apply_to_all_doctypes": 1,
				}
			).insert(ignore_permissions=True)
