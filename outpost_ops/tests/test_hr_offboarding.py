# Copyright (c) 2026, Aman Boora and contributors
# For license information, please see license.txt
"""Offboarding: the clearance gate, asset recovery and dues settlement.

> "The employee should not be marked as fully offboarded until mandatory clearance
> activities are completed."

hrms gates *employee creation* on the onboarding side and has no equivalent check
when somebody leaves, so this gate is entirely ours -- and it is the thing worth
testing hardest: nothing must be able to release an employee who still holds a
laptop or owes money.
"""

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_days, flt, nowdate

from outpost_ops.hr_ops.api import (
	complete_offboarding,
	get_offboarding_blockers,
	mark_clearance,
	refresh_offboarding_dues,
)
from outpost_ops.setup.hr_demo import COMPANY, make_employee_for_offboarding, setup_hr_demo

CLEARANCE_TEMPLATE = "Default Clearance"


class TestEmployeeOffboarding(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		setup_hr_demo()
		frappe.db.commit()

	def setUp(self):
		frappe.set_user("Administrator")
		self.employee = make_employee_for_offboarding()

	def make_offboarding(self, submit=True, **kwargs):
		doc = frappe.get_doc(
			{
				"doctype": "Employee Offboarding",
				"employee": self.employee,
				"resignation_date": nowdate(),
				"notice_period_days": 30,
				**kwargs,
			}
		)
		doc.insert()
		if submit:
			doc.submit()
		return doc

	def clear_all(self, doc, keep_pending=None):
		"""Tick every mandatory clearance except the ones named."""
		keep_pending = keep_pending or []
		doc.reload()
		for row in doc.clearances:
			if row.clearance_area not in keep_pending:
				row.status = "Completed"
		for row in doc.assets:
			row.is_returned = 1
		doc.save()
		return doc

	# ------------------------------------------------------------------
	# setup of the record
	# ------------------------------------------------------------------
	def test_last_working_date_follows_the_notice_period(self):
		doc = self.make_offboarding(submit=False)
		self.assertEqual(
			frappe.utils.getdate(doc.last_working_date),
			frappe.utils.getdate(add_days(nowdate(), 30)),
		)

	def test_clearances_come_from_the_template(self):
		doc = self.make_offboarding()

		template = frappe.get_doc("Offboarding Clearance Template", CLEARANCE_TEMPLATE)
		self.assertEqual(
			[row.clearance_area for row in doc.clearances],
			[row.clearance_area for row in template.clearances],
		)
		self.assertTrue(all(row.status == "Pending" for row in doc.clearances))

	def test_the_standard_separation_document_is_created(self):
		"""hrms owns the activity/task side of an exit; we create and track it."""
		doc = self.make_offboarding()

		self.assertTrue(doc.separation)
		separation = frappe.get_doc("Employee Separation", doc.separation)
		self.assertEqual(separation.employee, self.employee)

	def test_assets_in_custody_are_pulled_in(self):
		asset = make_asset_in_custody(self.employee)

		doc = self.make_offboarding()

		self.assertIn(asset, [row.asset for row in doc.assets])
		self.assertTrue(all(not row.is_returned for row in doc.assets))

	def test_a_second_open_offboarding_is_refused(self):
		self.make_offboarding()

		with self.assertRaises(frappe.ValidationError) as caught:
			self.make_offboarding()

		self.assertIn("already open", frappe.utils.strip_html(str(caught.exception)))

	# ------------------------------------------------------------------
	# the gate
	# ------------------------------------------------------------------
	def test_separation_is_blocked_while_a_mandatory_clearance_is_pending(self):
		doc = self.make_offboarding()

		with self.assertRaises(frappe.ValidationError) as caught:
			complete_offboarding(doc.name)

		message = frappe.utils.strip_html(str(caught.exception))
		self.assertIn("Mandatory clearance pending", message)
		self.assertEqual(frappe.db.get_value("Employee", self.employee, "status"), "Active")

	def test_an_optional_clearance_does_not_block(self):
		"""Only *mandatory* areas gate the exit."""
		doc = self.make_offboarding()
		optional = [row.clearance_area for row in doc.clearances if not row.is_mandatory]
		self.assertTrue(optional, "the demo template should have one optional area")

		self.clear_all(doc, keep_pending=optional)
		complete_offboarding(doc.name)

		doc.reload()
		self.assertEqual(doc.status, "Separated")

	def test_separation_is_blocked_while_company_property_is_held(self):
		make_asset_in_custody(self.employee)
		doc = self.make_offboarding()

		doc.reload()
		for row in doc.clearances:
			row.status = "Completed"
		doc.save()

		with self.assertRaises(frappe.ValidationError) as caught:
			complete_offboarding(doc.name)

		self.assertIn("not returned", frappe.utils.strip_html(str(caught.exception)))

	def test_separation_is_blocked_while_an_advance_is_unsettled(self):
		make_employee_advance(self.employee, paid=5000)
		doc = self.make_offboarding()
		self.clear_all(doc)

		with self.assertRaises(frappe.ValidationError) as caught:
			complete_offboarding(doc.name)

		self.assertIn("advance", frappe.utils.strip_html(str(caught.exception)).lower())

	def test_all_blockers_are_reported_at_once(self):
		"""HR sees the whole remaining list, not one item per attempt."""
		make_asset_in_custody(self.employee)
		make_employee_advance(self.employee, paid=5000)
		doc = self.make_offboarding()

		blockers = get_offboarding_blockers(doc.name)

		self.assertGreaterEqual(len(blockers), 3)
		joined = " ".join(blockers).lower()
		self.assertIn("clearance", joined)
		self.assertIn("property", joined)
		self.assertIn("advance", joined)

	def test_a_cleared_employee_can_be_separated(self):
		doc = self.make_offboarding()
		self.clear_all(doc)

		result = complete_offboarding(doc.name)

		self.assertEqual(result["status"], "Separated")
		employee = frappe.get_doc("Employee", self.employee)
		self.assertEqual(employee.status, "Left")
		self.assertEqual(
			frappe.utils.getdate(employee.relieving_date), frappe.utils.getdate(doc.last_working_date)
		)

	def test_separating_twice_is_refused(self):
		doc = self.make_offboarding()
		self.clear_all(doc)
		complete_offboarding(doc.name)

		with self.assertRaises(frappe.ValidationError):
			complete_offboarding(doc.name)

	def test_the_gate_can_be_relaxed_by_settings(self):
		"""Enforcement is configuration, not a constant in the code."""
		make_asset_in_custody(self.employee)
		doc = self.make_offboarding()

		frappe.db.set_single_value("HR Ops Settings", "enforce_clearance", 0)
		frappe.db.set_single_value("HR Ops Settings", "enforce_asset_return", 0)
		self.addCleanup(frappe.db.set_single_value, "HR Ops Settings", "enforce_clearance", 1)
		self.addCleanup(frappe.db.set_single_value, "HR Ops Settings", "enforce_asset_return", 1)

		complete_offboarding(doc.name)
		doc.reload()
		self.assertEqual(doc.status, "Separated")

	# ------------------------------------------------------------------
	# clearance and status
	# ------------------------------------------------------------------
	def test_marking_a_clearance_records_who_and_when(self):
		doc = self.make_offboarding()
		area = doc.clearances[0].clearance_area

		mark_clearance(doc.name, area, "Completed", remarks="handover done")

		doc.reload()
		row = next(r for r in doc.clearances if r.clearance_area == area)
		self.assertEqual(row.status, "Completed")
		self.assertEqual(row.completed_by, "Administrator")
		self.assertTrue(row.completed_on)
		self.assertEqual(row.remarks, "handover done")

	def test_reopening_a_clearance_clears_the_signature(self):
		doc = self.make_offboarding()
		area = doc.clearances[0].clearance_area
		mark_clearance(doc.name, area, "Completed")

		mark_clearance(doc.name, area, "Pending")

		doc.reload()
		row = next(r for r in doc.clearances if r.clearance_area == area)
		self.assertFalse(row.completed_by)
		self.assertFalse(row.completed_on)

	def test_status_moves_to_cleared_when_nothing_is_outstanding(self):
		doc = self.make_offboarding()
		self.assertIn(doc.status, ("Notice Period", "Clearance Pending"))

		self.clear_all(doc)
		doc.reload()
		self.assertEqual(doc.status, "Cleared")

	def test_an_unknown_clearance_area_is_refused(self):
		doc = self.make_offboarding()
		self.assertRaises(frappe.ValidationError, mark_clearance, doc.name, "Nonexistent Area")

	# ------------------------------------------------------------------
	# dues
	# ------------------------------------------------------------------
	def test_dues_are_read_live_from_the_source_documents(self):
		make_employee_advance(self.employee, paid=7500)
		doc = self.make_offboarding()

		dues = refresh_offboarding_dues(doc.name)

		self.assertEqual(flt(dues["advance_outstanding"]), 7500)
		doc.reload()
		self.assertEqual(flt(doc.advance_outstanding), 7500)
		self.assertTrue(doc.dues_refreshed_on)

	def test_settling_the_advance_clears_the_blocker(self):
		advance = make_employee_advance(self.employee, paid=5000)
		doc = self.make_offboarding()
		self.clear_all(doc)

		# The employee returns the money.
		frappe.db.set_value("Employee Advance", advance, "return_amount", 5000)

		complete_offboarding(doc.name)
		doc.reload()
		self.assertEqual(doc.status, "Separated")
		self.assertEqual(flt(doc.advance_outstanding), 0)

	# ------------------------------------------------------------------
	# cancellation
	# ------------------------------------------------------------------
	def test_cancelling_an_offboarding_cancels_the_separation(self):
		doc = self.make_offboarding()
		doc.cancel()

		doc.reload()
		self.assertEqual(doc.status, "Cancelled")
		if doc.separation:
			self.assertNotEqual(frappe.db.get_value("Employee Separation", doc.separation, "docstatus"), 1)
		self.assertEqual(frappe.db.get_value("Employee", self.employee, "status"), "Active")

	def test_a_separated_offboarding_cannot_be_cancelled(self):
		doc = self.make_offboarding()
		self.clear_all(doc)
		complete_offboarding(doc.name)

		doc.reload()
		with self.assertRaises(frappe.ValidationError) as caught:
			doc.cancel()

		self.assertIn("already been separated", frappe.utils.strip_html(str(caught.exception)))


# ----------------------------------------------------------------------
def make_asset_in_custody(employee: str) -> str:
	"""A laptop in this employee's custody, per ERPNext's own custodian field."""
	from outpost_ops.setup.asset_demo import ensure_items, ensure_location, make_asset

	ensure_items("Outpost Plant and Machinery")
	asset = make_asset(company=COMPANY, location=ensure_location(COMPANY), value=60_000)
	frappe.db.set_value("Asset", asset, "custodian", employee)
	return asset


def get_employee_advance_account(company: str) -> str:
	"""The Employee Advances account, typed as Receivable.

	ERPNext insists an advance account is of type "Receivable" (an advance is money
	the employee owes back), but the Indian "Standard with Numbers" chart ships
	"Employee Advances" with no account type set. Stamping the type is part of
	setting up advances on such a site, so the fixture does it once.
	"""
	account = frappe.db.get_value(
		"Account",
		{"company": company, "is_group": 0, "account_name": ("like", "%Employee Advance%")},
		"name",
	)
	if not account:
		account = frappe.db.get_value(
			"Account", {"company": company, "is_group": 0, "account_type": "Receivable"}, "name"
		)

	if account and frappe.db.get_value("Account", account, "account_type") != "Receivable":
		frappe.db.set_value("Account", account, "account_type", "Receivable")

	return account


def make_employee_advance(employee: str, paid: float) -> str:
	"""An advance paid out and not yet claimed or returned."""
	company = frappe.db.get_value("Employee", employee, "company")
	advance_account = get_employee_advance_account(company)

	advance = frappe.get_doc(
		{
			"doctype": "Employee Advance",
			"employee": employee,
			"company": company,
			"posting_date": nowdate(),
			"purpose": "Travel to plant",
			"advance_amount": paid,
			"advance_account": advance_account,
			"currency": frappe.db.get_value("Company", company, "default_currency"),
			"exchange_rate": 1,
		}
	)
	advance.flags.ignore_permissions = True
	advance.flags.ignore_mandatory = True
	advance.insert()
	advance.submit()

	# Mark it paid without going through a Payment Entry: the offboarding rule cares
	# about the outstanding figure, and a full payment cycle would test ERPNext, not us.
	frappe.db.set_value("Employee Advance", advance.name, {"paid_amount": paid, "status": "Paid"})
	return advance.name
