# Copyright (c) 2026, Aman Boora and contributors
# For license information, please see license.txt
"""Employee offboarding.

Flow: Resignation → Approval → Notice Period → Clearance → Asset Recovery →
Loan/Advance Settlement → Final Settlement → Exit Interview → Separation.

Division of labour with hrms:

* ``Employee Separation`` (standard) owns the *activities* -- it creates a Project
  and a Task per activity and rolls up their status. This document creates it and
  tracks it, so none of that is reimplemented.
* This document owns what ERPNext has nowhere to keep: the department clearance
  matrix, company property to recover, and the outstanding loan / advance /
  expense-claim / leave figures that decide the final settlement.

The gate that matters: an employee is **not** separated until every mandatory
clearance is done. hrms only gates *employee creation* on the onboarding side and
has no equivalent check when someone leaves, so nothing standard prevents releasing
a person who still holds a laptop and owes money.
"""

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import add_days, flt, getdate, now_datetime, nowdate

from outpost_ops.hr_ops.doctype.hr_ops_settings.hr_ops_settings import get_setting


class EmployeeOffboarding(Document):
	# ------------------------------------------------------------------
	# validation
	# ------------------------------------------------------------------
	def validate(self):
		self.validate_employee()
		self.set_dates()
		self.set_manager()
		self.validate_clearance_rows()

		if self.docstatus == 0:
			self.status = "Draft"

	def validate_employee(self):
		employee = frappe.db.get_value(
			"Employee",
			self.employee,
			["status", "company", "department", "designation", "relieving_date", "date_of_joining"],
			as_dict=True,
		)
		if not employee:
			frappe.throw(_("Employee {0} does not exist.").format(self.employee))

		if employee.status == "Left" and self.docstatus == 0:
			frappe.throw(
				_("Employee {0} has already left.").format(frappe.bold(self.employee)),
				title=_("Already Separated"),
			)

		duplicate = frappe.db.exists(
			"Employee Offboarding",
			{"employee": self.employee, "docstatus": ("<", 2), "name": ("!=", self.name)},
		)
		if duplicate:
			frappe.throw(
				_("Offboarding {0} is already open for this employee.").format(frappe.bold(duplicate)),
				title=_("Duplicate Offboarding"),
			)

		self.company = employee.company

	def set_dates(self):
		if not self.resignation_date:
			self.resignation_date = nowdate()

		if not self.last_working_date and self.notice_period_days:
			self.last_working_date = add_days(getdate(self.resignation_date), int(self.notice_period_days))

		if getdate(self.last_working_date) < getdate(self.resignation_date):
			frappe.throw(_("Last Working Date cannot be before the Resignation Date."))

		joining_date = frappe.db.get_value("Employee", self.employee, "date_of_joining")
		if joining_date and getdate(self.resignation_date) < getdate(joining_date):
			frappe.throw(
				_("Resignation Date cannot be before the joining date ({0}).").format(
					frappe.format_value(joining_date, {"fieldtype": "Date"})
				)
			)

	def set_manager(self):
		if not self.reporting_manager:
			self.reporting_manager = frappe.db.get_value("Employee", self.employee, "reports_to")

		self.reports_to_user = (
			frappe.db.get_value("Employee", self.reporting_manager, "user_id")
			if self.reporting_manager
			else None
		)

	def validate_clearance_rows(self):
		"""Stamp who completed a clearance, and when, the moment it flips."""
		for row in self.clearances:
			if row.status in ("Completed", "Waived"):
				if not row.completed_by:
					row.completed_by = frappe.session.user
				if not row.completed_on:
					row.completed_on = now_datetime()
			else:
				row.completed_by = None
				row.completed_on = None

	# ------------------------------------------------------------------
	# submit
	# ------------------------------------------------------------------
	def before_submit(self):
		if not self.clearances:
			self.apply_clearance_template()
		if not self.assets:
			self.pull_assets_in_custody()
		self.refresh_dues(save=False)

	def on_submit(self):
		self.create_separation()
		self.update_status()

	def apply_clearance_template(self):
		"""Fill the clearance matrix from the matching template.

		Data-driven for the same reason as onboarding: which departments must sign
		off differs by department and designation, and HR must be able to change it
		without a developer.
		"""
		template = resolve_clearance_template(self.department, self.designation, self.company)
		if not template:
			return

		for row in frappe.get_doc("Offboarding Clearance Template", template).clearances:
			self.append(
				"clearances",
				{
					"clearance_area": row.clearance_area,
					"responsible_role": row.responsible_role,
					"responsible_user": row.responsible_user,
					"is_mandatory": row.is_mandatory,
					"status": "Pending",
				},
			)

	def pull_assets_in_custody(self):
		"""Company property the employee is holding, per ERPNext's own custody field."""
		for asset in frappe.get_all(
			"Asset",
			filters={"custodian": self.employee, "docstatus": 1, "status": ("not in", ("Scrapped", "Sold"))},
			fields=["name", "asset_name"],
		):
			self.append(
				"assets",
				{"asset": asset.name, "description": asset.asset_name, "quantity": 1, "is_returned": 0},
			)

	def create_separation(self):
		"""Hand the activity/task work to the standard hrms document."""
		if self.separation:
			return

		separation = frappe.get_doc(
			{
				"doctype": "Employee Separation",
				"employee": self.employee,
				"company": self.company,
				"department": self.department,
				"designation": self.designation,
				"resignation_letter_date": self.resignation_date,
				"boarding_begins_on": self.resignation_date,
				"exit_interview": self.exit_interview,
			}
		)
		separation.flags.ignore_permissions = True
		separation.flags.ignore_mandatory = True
		separation.insert()

		# Only submit when there is something for the boarding engine to do -- it
		# creates a Project and one Task per activity, and an empty separation would
		# leave an empty project lying around.
		if separation.activities:
			separation.submit()

		self.db_set("separation", separation.name)
		self.separation = separation.name

	# ------------------------------------------------------------------
	# dues
	# ------------------------------------------------------------------
	@frappe.whitelist()
	def refresh_dues(self, save: bool = True):
		"""Recompute what the employee still owes or is owed.

		Read live from the source documents rather than stored once, so a settlement
		made after this record was created is reflected.
		"""
		self.loan_outstanding = get_loan_outstanding(self.employee)
		self.advance_outstanding = get_advance_outstanding(self.employee)
		self.expense_claims_pending = get_unpaid_expense_claims(self.employee)
		self.leave_balance_days = get_leave_balance(self.employee, self.last_working_date)
		self.dues_refreshed_on = now_datetime()

		if save and self.docstatus == 1:
			for field in (
				"loan_outstanding",
				"advance_outstanding",
				"expense_claims_pending",
				"leave_balance_days",
				"dues_refreshed_on",
			):
				self.db_set(field, self.get(field), update_modified=False)

		return {
			"loan_outstanding": flt(self.loan_outstanding),
			"advance_outstanding": flt(self.advance_outstanding),
			"expense_claims_pending": flt(self.expense_claims_pending),
			"leave_balance_days": flt(self.leave_balance_days),
		}

	# ------------------------------------------------------------------
	# the gate
	# ------------------------------------------------------------------
	@frappe.whitelist()
	def complete_offboarding(self):
		"""Mark the employee as separated -- if, and only if, everything is settled."""
		if self.docstatus != 1:
			frappe.throw(_("Submit the offboarding first."))

		if self.status == "Separated":
			frappe.throw(_("This employee is already separated."))

		self.refresh_dues(save=True)
		blockers = self.get_blockers()

		if blockers:
			frappe.throw(
				_("{0} cannot be marked as separated yet:").format(frappe.bold(self.employee_name))
				+ "<ul><li>"
				+ "</li><li>".join(blockers)
				+ "</li></ul>",
				title=_("Offboarding Incomplete"),
			)

		self.mark_employee_left()
		self.db_set("status", "Separated")
		self.reload()

		return {"status": self.status, "employee": self.employee}

	def get_blockers(self) -> list[str]:
		"""Everything still standing between this employee and separation.

		Returned as a list rather than thrown one at a time, so HR sees the whole
		remaining picture instead of discovering it item by item.
		"""
		blockers = []

		if get_setting("enforce_clearance"):
			pending = [
				row.clearance_area
				for row in self.clearances
				if row.is_mandatory and row.status not in ("Completed", "Waived")
			]
			if pending:
				blockers.append(_("Mandatory clearance pending: {0}").format(", ".join(pending)))

		if get_setting("enforce_asset_return"):
			held = [row.description or row.asset for row in self.assets if not row.is_returned]
			if held:
				blockers.append(_("Company property not returned: {0}").format(", ".join(held)))

		if get_setting("enforce_dues_settled"):
			if flt(self.loan_outstanding) > 0:
				blockers.append(
					_("Employee loan outstanding: {0}").format(
						frappe.format_value(self.loan_outstanding, {"fieldtype": "Currency"})
					)
				)
			if flt(self.advance_outstanding) > 0:
				blockers.append(
					_("Employee advance unclaimed: {0}").format(
						frappe.format_value(self.advance_outstanding, {"fieldtype": "Currency"})
					)
				)

		if get_setting("enforce_exit_interview") and not self.exit_interview:
			blockers.append(_("Exit interview not recorded"))

		return blockers

	def mark_employee_left(self):
		"""Close the employee record through ERPNext's own fields."""
		employee = frappe.get_doc("Employee", self.employee)
		employee.status = "Left"
		employee.relieving_date = self.last_working_date
		employee.flags.ignore_permissions = True
		employee.flags.ignore_validate_update_after_submit = True
		employee.save()

		if self.separation and frappe.db.exists("Employee Separation", self.separation):
			separation = frappe.get_doc("Employee Separation", self.separation)
			if separation.docstatus == 1 and separation.boarding_status != "Completed":
				separation.db_set("boarding_status", "Completed")

	# ------------------------------------------------------------------
	# status
	# ------------------------------------------------------------------
	def update_status(self):
		"""Derive the status instead of letting a user set it."""
		if self.docstatus == 2:
			status = "Cancelled"
		elif self.status == "Separated":
			status = "Separated"
		elif self.get_blockers():
			status = (
				"Notice Period"
				if getdate(nowdate()) < getdate(self.last_working_date)
				else "Clearance Pending"
			)
		else:
			status = "Cleared"

		self.db_set("status", status)

	def before_update_after_submit(self):
		"""Stamp clearance signatures on a submitted document.

		Must be *before* the write: ``validate`` does not run for an
		update-after-submit, and anything set in ``on_update_after_submit`` happens
		after the row has already been saved and would never reach the database.
		"""
		self.validate_clearance_rows()

	def on_update_after_submit(self):
		"""Clearances are ticked during the notice period, so the status keeps up."""
		if self.status != "Separated":
			self.update_status()

	def on_cancel(self):
		if self.status == "Separated":
			frappe.throw(
				_("This employee has already been separated. Reactivate the Employee record first."),
				title=_("Cannot Cancel"),
			)

		if self.separation and frappe.db.exists("Employee Separation", self.separation):
			separation = frappe.get_doc("Employee Separation", self.separation)
			if separation.docstatus == 1:
				separation.flags.ignore_permissions = True
				separation.cancel()

		self.db_set("status", "Cancelled")


# ----------------------------------------------------------------------
# dues helpers -- each reads the live source document
# ----------------------------------------------------------------------
def get_loan_outstanding(employee: str) -> float:
	"""Unpaid principal on Employee loans, from the lending app.

	``lending`` is an optional app, so its absence is not an error -- it just means
	there are no loans to settle.
	"""
	if not frappe.db.exists("DocType", "Loan"):
		return 0.0

	loans = frappe.get_all(
		"Loan",
		filters={
			"applicant_type": "Employee",
			"applicant": employee,
			"docstatus": 1,
			"status": ("not in", ("Closed", "Cancelled")),
		},
		fields=["name", "disbursed_amount", "total_principal_paid", "written_off_amount"],
	)

	return flt(
		sum(
			max(flt(loan.disbursed_amount) - flt(loan.total_principal_paid) - flt(loan.written_off_amount), 0)
			for loan in loans
		)
	)


def get_advance_outstanding(employee: str) -> float:
	"""Advance money paid out but neither claimed nor returned."""
	advances = frappe.get_all(
		"Employee Advance",
		filters={"employee": employee, "docstatus": 1},
		fields=["paid_amount", "claimed_amount", "return_amount"],
	)

	return flt(
		sum(
			max(flt(row.paid_amount) - flt(row.claimed_amount) - flt(row.return_amount), 0)
			for row in advances
		)
	)


def get_unpaid_expense_claims(employee: str) -> float:
	"""Approved claims the company still owes the employee."""
	claims = frappe.get_all(
		"Expense Claim",
		filters={"employee": employee, "docstatus": 1, "approval_status": "Approved"},
		fields=["total_sanctioned_amount", "total_amount_reimbursed"],
	)

	return flt(
		sum(max(flt(row.total_sanctioned_amount) - flt(row.total_amount_reimbursed), 0) for row in claims)
	)


def get_leave_balance(employee: str, as_on: str | None = None) -> float:
	"""Unused leave across allocations, for encashment or lapse."""
	from hrms.hr.doctype.leave_application.leave_application import get_leave_details

	try:
		details = get_leave_details(employee, as_on or nowdate())
	except Exception:
		# A missing leave period or holiday list must not block an exit.
		return 0.0

	return flt(
		sum(flt(row.get("remaining_leaves")) for row in (details.get("leave_allocation") or {}).values())
	)


# ----------------------------------------------------------------------
def resolve_clearance_template(
	department: str | None, designation: str | None, company: str | None
) -> str | None:
	"""Most specific enabled template wins; explicit priority wins over that.

	Same matching rules as the onboarding checklist template, deliberately -- one
	mental model for both halves of the lifecycle.
	"""
	from outpost_ops.hr_ops.template import pick_template

	return pick_template("Offboarding Clearance Template", department, designation, company)
