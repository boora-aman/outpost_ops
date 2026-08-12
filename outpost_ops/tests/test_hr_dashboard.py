# Copyright (c) 2026, Aman Boora and contributors
# For license information, please see license.txt
"""The Centralized HRMS dashboard.

Assertions are on *deltas*, not absolutes: this runs against a working site whose
data grows, and a test that hardcodes "12 employees" fails for reasons that have
nothing to do with the code.

The last test is the one that matters most -- a dashboard tile is a read, and a read
that ignores permissions leaks the other company's headcount.
"""

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_days, flt, nowdate

from outpost_ops.hr_ops.api import get_hr_dashboard
from outpost_ops.setup.hr_demo import (
	COMPANY,
	PASSWORD,
	department_name,
	make_employee_for_offboarding,
	setup_hr_demo,
)
from outpost_ops.tests.utils import OTHER_COMPANY

MOONLIGHT_HR = "hr.manager@moonlight.test"


class TestHrDashboard(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		setup_hr_demo()
		frappe.db.commit()

	def setUp(self):
		frappe.set_user("Administrator")

	def dashboard(self, company=COMPANY):
		return get_hr_dashboard(company=company)

	# ------------------------------------------------------------------
	def test_dashboard_reports_every_required_group(self):
		"""The requirement lists five groups of numbers; all must be present."""
		data = self.dashboard()

		for group in ("employee", "attendance", "leave", "pms", "financial"):
			self.assertIn(group, data)

		self.assertEqual(set(data["employee"]), {"total", "active", "new_joiners", "leaving", "left"})
		self.assertEqual(
			set(data["attendance"]), {"present", "absent", "on_leave", "half_day", "late", "marked"}
		)
		self.assertEqual(set(data["leave"]), {"pending", "approved", "rejected"})
		self.assertEqual(set(data["pms"]), {"pending", "completed", "overdue"})
		for key in ("employee_advances", "advance_outstanding", "employee_loans", "loan_outstanding"):
			self.assertIn(key, data["financial"])

	def test_a_new_employee_moves_the_headcount(self):
		before = self.dashboard()["employee"]

		make_employee_for_offboarding()

		after = self.dashboard()["employee"]
		self.assertEqual(after["total"], before["total"] + 1)
		self.assertEqual(after["active"], before["active"] + 1)

	def test_attendance_counts_present_absent_and_late(self):
		employee = make_employee_for_offboarding()
		before = self.dashboard()["attendance"]

		mark_attendance(employee, status="Present", late_entry=1)

		after = self.dashboard()["attendance"]
		self.assertEqual(after["present"], before["present"] + 1)
		self.assertEqual(after["late"], before["late"] + 1, "late_entry is a flag, not a status")
		self.assertEqual(after["marked"], before["marked"] + 1)

	def test_leave_counts_follow_application_status(self):
		employee = make_employee_for_offboarding()
		before = self.dashboard()["leave"]

		make_leave_application(employee)

		after = self.dashboard()["leave"]
		self.assertEqual(after["pending"], before["pending"] + 1)

	def test_pms_counts_pending_completed_and_overdue(self):
		employee = make_employee_for_offboarding()
		before = self.dashboard()["pms"]

		# A review whose window closed last month and is still a draft.
		make_appraisal(employee, end_date=add_days(nowdate(), -30))

		after = self.dashboard()["pms"]
		self.assertEqual(after["pending"], before["pending"] + 1)
		self.assertEqual(after["overdue"], before["overdue"] + 1)

	def test_financial_tiles_sum_the_outstanding_amounts(self):
		from outpost_ops.tests.test_hr_offboarding import make_employee_advance

		employee = make_employee_for_offboarding()
		before = self.dashboard()["financial"]

		make_employee_advance(employee, paid=12_000)

		after = self.dashboard()["financial"]
		self.assertEqual(after["employee_advances"], before["employee_advances"] + 1)
		self.assertEqual(flt(after["advance_outstanding"]), flt(before["advance_outstanding"]) + 12_000)

	def test_boarding_tiles_track_work_in_flight(self):
		from outpost_ops.setup.hr_demo import make_onboarding

		before = self.dashboard()["boarding"]
		make_onboarding(designation="Production Operator", department="Production")

		after = self.dashboard()["boarding"]
		self.assertEqual(after["onboarding_in_progress"], before["onboarding_in_progress"] + 1)

	# ------------------------------------------------------------------
	def test_the_dashboard_respects_company_isolation(self):
		"""An HR user of one company must not learn the other's headcount.

		This is why every count goes through get_list rather than frappe.db.count --
		the latter ignores permissions entirely and would have quietly passed.
		"""
		ensure_moonlight_hr()
		employee = make_employee_for_offboarding()  # a Sunrise employee
		frappe.db.commit()

		frappe.set_user(MOONLIGHT_HR)
		self.addCleanup(frappe.set_user, "Administrator")

		# Asking for their own company: the Sunrise employee is not there.
		own = get_hr_dashboard(company=OTHER_COMPANY)
		visible = frappe.get_list(
			"Employee", filters={"name": employee}, fields=["name"], ignore_permissions=False
		)
		self.assertEqual(visible, [], "a Sunrise employee was visible to a Moonlight HR user")

		# Asking for *all* companies still only counts what they may see.
		unscoped = get_hr_dashboard()
		self.assertEqual(
			unscoped["employee"]["total"],
			own["employee"]["total"],
			"an unscoped dashboard leaked the other company's employees",
		)


# ----------------------------------------------------------------------
def ensure_moonlight_hr():
	"""An HR Manager restricted to the other company."""
	if not frappe.db.exists("User", MOONLIGHT_HR):
		frappe.get_doc(
			{
				"doctype": "User",
				"email": MOONLIGHT_HR,
				"first_name": "Divya",
				"last_name": "HRManager",
				"send_welcome_email": 0,
				"new_password": PASSWORD,
				"roles": [{"role": "HR Manager"}, {"role": "HR User"}],
			}
		).insert(ignore_permissions=True)

	if not frappe.db.exists(
		"User Permission", {"user": MOONLIGHT_HR, "allow": "Company", "for_value": OTHER_COMPANY}
	):
		frappe.get_doc(
			{
				"doctype": "User Permission",
				"user": MOONLIGHT_HR,
				"allow": "Company",
				"for_value": OTHER_COMPANY,
				"apply_to_all_doctypes": 1,
			}
		).insert(ignore_permissions=True)


def mark_attendance(employee: str, status: str = "Present", late_entry: int = 0, date: str | None = None):
	doc = frappe.get_doc(
		{
			"doctype": "Attendance",
			"employee": employee,
			"attendance_date": date or nowdate(),
			"status": status,
			"late_entry": late_entry,
			"company": frappe.db.get_value("Employee", employee, "company"),
		}
	)
	doc.flags.ignore_permissions = True
	doc.insert()
	doc.submit()
	return doc.name


def make_leave_application(employee: str) -> str:
	leave_type = frappe.db.get_value("Leave Type", {"is_lwp": 1}, "name") or ensure_leave_type()

	doc = frappe.get_doc(
		{
			"doctype": "Leave Application",
			"employee": employee,
			"leave_type": leave_type,
			"from_date": add_days(nowdate(), 5),
			"to_date": add_days(nowdate(), 5),
			"status": "Open",
			"company": frappe.db.get_value("Employee", employee, "company"),
		}
	)
	doc.flags.ignore_permissions = True
	doc.flags.ignore_mandatory = True
	doc.insert()
	return doc.name


def ensure_leave_type() -> str:
	"""Leave without pay: no allocation needed, so the test stays about the tile."""
	name = "Outpost Test LWP"
	if not frappe.db.exists("Leave Type", name):
		frappe.get_doc(
			{"doctype": "Leave Type", "leave_type_name": name, "is_lwp": 1, "include_holiday": 1}
		).insert(ignore_permissions=True)
	return name


def ensure_appraisal_cycle(company: str, end_date: str) -> str:
	"""Appraisal requires a cycle, so the fixture supplies one."""
	name = f"Outpost Review {end_date}"
	if not frappe.db.exists("Appraisal Cycle", name):
		doc = frappe.get_doc(
			{
				"doctype": "Appraisal Cycle",
				"cycle_name": name,
				"company": company,
				"start_date": add_days(end_date, -60),
				"end_date": end_date,
			}
		)
		doc.flags.ignore_permissions = True
		doc.flags.ignore_mandatory = True
		doc.insert()
	return name


def make_appraisal(employee: str, end_date: str) -> str:
	company = frappe.db.get_value("Employee", employee, "company")
	doc = frappe.get_doc(
		{
			"doctype": "Appraisal",
			"appraisal_cycle": ensure_appraisal_cycle(company, end_date),
			"employee": employee,
			"company": company,
			"department": frappe.db.get_value("Employee", employee, "department")
			or department_name("Production"),
			"designation": frappe.db.get_value("Employee", employee, "designation"),
			"start_date": add_days(end_date, -60),
			"end_date": end_date,
		}
	)
	doc.flags.ignore_permissions = True
	doc.flags.ignore_mandatory = True
	doc.insert()
	return doc.name
