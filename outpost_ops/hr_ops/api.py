# Copyright (c) 2026, Aman Boora and contributors
# For license information, please see license.txt
"""Centralized HR dashboard and offboarding actions.

Every count goes through ``frappe.get_list``/``frappe.db.count`` with the session's
permissions applied, and every one is company-filterable. An HR user of one company
must not learn the other company's headcount from a dashboard tile.
"""

import frappe
from frappe import _
from frappe.utils import add_days, flt, get_first_day, get_last_day, getdate, nowdate

from outpost_ops.hr_ops.doctype.employee_offboarding.employee_offboarding import (
	get_advance_outstanding,
	get_loan_outstanding,
	get_unpaid_expense_claims,
)

PMS_DOCTYPE = "Appraisal"  # ERPNext's name for a performance review


@frappe.whitelist()
def get_hr_dashboard(company: str | None = None, date: str | None = None) -> dict:
	"""Every number on the HR Central dashboard, in one call.

	One call rather than a dozen because a dashboard that loads in twelve requests
	shows twelve different moments in time.
	"""
	frappe.has_permission("Employee", ptype="read", throw=True)

	as_on = getdate(date or nowdate())
	scope = {"company": company} if company else {}

	return {
		"as_on": str(as_on),
		"company": company,
		"employee": get_employee_counts(scope, as_on),
		"attendance": get_attendance_counts(scope, as_on),
		"leave": get_leave_counts(scope),
		"pms": get_pms_counts(scope, as_on),
		"financial": get_financial_counts(scope),
		"boarding": get_boarding_counts(scope),
	}


# ---------------------------------------------------------------------------
def get_employee_counts(scope: dict, as_on) -> dict:
	"""Total, active, new joiners this month, and people on their way out."""
	month_start = get_first_day(as_on)
	month_end = get_last_day(as_on)

	return {
		"total": count("Employee", scope),
		"active": count("Employee", {**scope, "status": "Active"}),
		"new_joiners": count("Employee", {**scope, "date_of_joining": ("between", [month_start, month_end])}),
		# Notice served but not yet gone -- the number HR plans replacements from.
		"leaving": count(
			"Employee",
			{**scope, "status": "Active", "relieving_date": ("between", [as_on, add_days(as_on, 365)])},
		),
		"left": count("Employee", {**scope, "status": "Left"}),
	}


def get_attendance_counts(scope: dict, as_on) -> dict:
	"""Today's attendance. ``late_entry`` is a flag on Attendance, not a status."""
	day = {**scope, "attendance_date": as_on, "docstatus": 1}

	return {
		"present": count("Attendance", {**day, "status": "Present"}),
		"absent": count("Attendance", {**day, "status": "Absent"}),
		"on_leave": count("Attendance", {**day, "status": "On Leave"}),
		"half_day": count("Attendance", {**day, "status": "Half Day"}),
		"late": count("Attendance", {**day, "late_entry": 1}),
		"marked": count("Attendance", day),
	}


def get_leave_counts(scope: dict) -> dict:
	return {
		"pending": count("Leave Application", {**scope, "status": "Open", "docstatus": ("<", 2)}),
		"approved": count("Leave Application", {**scope, "status": "Approved", "docstatus": 1}),
		"rejected": count("Leave Application", {**scope, "status": "Rejected", "docstatus": ("<", 2)}),
	}


def get_pms_counts(scope: dict, as_on) -> dict:
	"""Performance reviews.

	``Appraisal`` in hrms 15 has no ``status`` field -- it is a submittable document,
	so a draft is a review in progress and a submitted one is finished. Overdue means
	still in draft after its review window (its own ``end_date``, or the appraisal
	cycle's) has closed.
	"""
	if not frappe.db.exists("DocType", PMS_DOCTYPE):
		return {"pending": 0, "completed": 0, "overdue": 0}

	pending_filters = {**scope, "docstatus": 0}

	overdue = 0
	for row in rows(PMS_DOCTYPE, pending_filters, ["name", "end_date", "appraisal_cycle"]):
		end_date = row.end_date or (
			frappe.db.get_value("Appraisal Cycle", row.appraisal_cycle, "end_date")
			if row.appraisal_cycle
			else None
		)
		if end_date and getdate(end_date) < as_on:
			overdue += 1

	return {
		"pending": count(PMS_DOCTYPE, pending_filters),
		"completed": count(PMS_DOCTYPE, {**scope, "docstatus": 1}),
		"overdue": overdue,
	}


def get_financial_counts(scope: dict) -> dict:
	"""Advances, loans and what is still owed on them."""
	advances = rows(
		"Employee Advance",
		{**scope, "docstatus": 1},
		["employee", "paid_amount", "claimed_amount", "return_amount"],
	)
	advance_outstanding = sum(
		max(flt(row.paid_amount) - flt(row.claimed_amount) - flt(row.return_amount), 0) for row in advances
	)

	loans = []
	if frappe.db.exists("DocType", "Loan"):
		loan_filters = {
			"applicant_type": "Employee",
			"docstatus": 1,
			"status": ("not in", ("Closed", "Cancelled")),
		}
		if scope.get("company"):
			loan_filters["company"] = scope["company"]

		loans = rows(
			"Loan",
			loan_filters,
			["name", "applicant", "disbursed_amount", "total_principal_paid", "written_off_amount"],
		)

	loan_outstanding = sum(
		max(flt(row.disbursed_amount) - flt(row.total_principal_paid) - flt(row.written_off_amount), 0)
		for row in loans
	)

	return {
		"employee_advances": len(advances),
		"advance_outstanding": flt(advance_outstanding),
		"employee_loans": len(loans),
		"loan_outstanding": flt(loan_outstanding),
		"lending_installed": bool(frappe.db.exists("DocType", "Loan")),
	}


def get_boarding_counts(scope: dict) -> dict:
	"""Onboarding and offboarding in flight, plus overdue boarding tasks."""
	from outpost_ops.hr_ops.escalation import OPEN_TASK_STATUS

	onboarding_scope = {**scope, "docstatus": 1}

	overdue_filters = {
		"status": ("in", OPEN_TASK_STATUS),
		"exp_end_date": ("<", nowdate()),
		"custom_boarding_name": ("is", "set"),
	}
	if scope.get("company"):
		overdue_filters["company"] = scope["company"]

	return {
		"onboarding_in_progress": count(
			"Employee Onboarding", {**onboarding_scope, "boarding_status": ("in", ("Pending", "In Process"))}
		),
		"onboarding_completed": count(
			"Employee Onboarding", {**onboarding_scope, "boarding_status": "Completed"}
		),
		"offboarding_in_progress": count(
			"Employee Offboarding",
			{**onboarding_scope, "status": ("in", ("Notice Period", "Clearance Pending", "Cleared"))},
		),
		"offboarding_separated": count("Employee Offboarding", {**onboarding_scope, "status": "Separated"}),
		"overdue_boarding_tasks": count("Task", overdue_filters),
	}


def count(doctype: str, filters: dict) -> int:
	"""Permission-aware count.

	``frappe.db.count`` and ``frappe.get_all`` both ignore permissions, so either
	would report the whole site's numbers to a company-scoped user. ``get_list``
	applies the same rules as the list view.
	"""
	if not frappe.db.exists("DocType", doctype):
		return 0

	try:
		result = frappe.get_list(
			doctype,
			filters=filters,
			fields=["count(name) as total"],
			ignore_permissions=False,
		)
	except frappe.PermissionError:
		# A tile the user may not see reads as zero. Raising would take the whole
		# dashboard down because one optional module is not theirs -- an HR Manager
		# has no reason to hold Loan permissions, for instance.
		return 0

	return int(result[0]["total"]) if result else 0


def rows(doctype: str, filters: dict, fields: list[str]) -> list:
	"""Permission-aware rows, for the tiles that need to sum rather than count.

	Same rule as ``count``: no permission means no data, not an exception.
	"""
	if not frappe.db.exists("DocType", doctype):
		return []

	try:
		return frappe.get_list(
			doctype, filters=filters, fields=fields, limit_page_length=0, ignore_permissions=False
		)
	except frappe.PermissionError:
		return []


# ---------------------------------------------------------------------------
# offboarding actions
# ---------------------------------------------------------------------------
@frappe.whitelist()
def refresh_offboarding_dues(offboarding: str) -> dict:
	doc = frappe.get_doc("Employee Offboarding", offboarding)
	doc.check_permission("write")
	return doc.refresh_dues(save=True)


@frappe.whitelist()
def complete_offboarding(offboarding: str) -> dict:
	doc = frappe.get_doc("Employee Offboarding", offboarding)
	doc.check_permission("submit")
	return doc.complete_offboarding()


@frappe.whitelist()
def get_offboarding_blockers(offboarding: str) -> list[str]:
	"""What is still standing in the way -- shown on the form, not discovered on click."""
	doc = frappe.get_doc("Employee Offboarding", offboarding)
	doc.check_permission("read")
	return doc.get_blockers()


@frappe.whitelist()
def get_employee_dues(employee: str) -> dict:
	"""Live dues for one employee, usable outside an offboarding record."""
	frappe.has_permission("Employee", doc=employee, ptype="read", throw=True)

	return {
		"employee": employee,
		"loan_outstanding": get_loan_outstanding(employee),
		"advance_outstanding": get_advance_outstanding(employee),
		"expense_claims_pending": get_unpaid_expense_claims(employee),
	}


@frappe.whitelist()
def mark_clearance(
	offboarding: str, clearance_area: str, status: str = "Completed", remarks: str | None = None
):
	"""Tick one clearance row.

	A separate endpoint because department heads sign off one area at a time, and
	each needs write permission on the offboarding record to do it.
	"""
	if status not in ("Pending", "Completed", "Waived"):
		frappe.throw(_("Invalid clearance status: {0}").format(status))

	doc = frappe.get_doc("Employee Offboarding", offboarding)
	doc.check_permission("write")

	row = next((r for r in doc.clearances if r.clearance_area == clearance_area), None)
	if not row:
		frappe.throw(_("{0} is not a clearance area on this record.").format(clearance_area))

	row.status = status
	row.remarks = remarks or row.remarks
	doc.save()

	return {"clearance_area": clearance_area, "status": row.status, "offboarding_status": doc.status}
