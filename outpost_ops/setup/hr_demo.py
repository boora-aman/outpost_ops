# Copyright (c) 2026, Aman Boora and contributors
# For license information, please see license.txt
"""Sample HR data: departments, designations, employees and both templates.

Run with::

    bench --site <site> execute outpost_ops.setup.hr_demo.setup_hr_demo

Idempotent. The two onboarding templates are deliberately similar -- same
designation, different department -- because that is the case the standard
designation-only template cannot express, and the reviewer should be able to see
the difference by creating one Employee Onboarding each way.
"""

import frappe
from frappe.utils import add_days, nowdate

COMPANY = "Sunrise Foods"
ABBR = "SF"

DEPARTMENTS = ["Finance", "Information Technology", "Production"]
DESIGNATIONS = ["Senior Accountant", "Production Operator", "IT Administrator"]

HOLIDAY_LIST = "Outpost Holidays"

# (email, first, last, designation, department, roles, reports_to_email)
EMPLOYEES = [
	(
		"hr.manager@sunrise.test",
		"Neha",
		"HRManager",
		"IT Administrator",
		"Information Technology",
		["HR Manager", "HR User"],
		None,
	),
	(
		"it.head@sunrise.test",
		"Rahul",
		"ITHead",
		"IT Administrator",
		"Information Technology",
		["HR User"],
		None,
	),
	(
		"it.exec@sunrise.test",
		"Sanjay",
		"ITExecutive",
		"IT Administrator",
		"Information Technology",
		["HR User"],
		"it.head@sunrise.test",
	),
	(
		"fin.head@sunrise.test",
		"Anita",
		"FinanceHead",
		"Senior Accountant",
		"Finance",
		["Accounts User"],
		None,
	),
]

PASSWORD = "OutpostOps@2026"

FINANCE_TEMPLATE = {
	"title": "Finance · Senior Accountant",
	"department": "Finance",
	"designation": "Senior Accountant",
	"priority": 10,
	"documents": [
		("PAN Card", 1, "HR User"),
		("Aadhaar", 1, "HR User"),
		("Degree Certificate", 1, "HR User"),
		("Previous Form 16", 0, "HR User"),
	],
	"assets": [("Laptop", "HR User", 1), ("Access Card", "HR User", 1)],
	"tasks": [
		("Collect statutory documents", "HR User", 0, 2, 1, 1),
		("Create Tally and ERP logins", "HR User", 1, 3, 2, 0),
		("Add to payroll and open salary account", "Accounts User", 2, 5, 3, 0),
		("Finance induction", "Accounts User", 5, 7, 4, 0),
	],
}

PRODUCTION_TEMPLATE = {
	"title": "Production · Production Operator",
	"department": "Production",
	"designation": "Production Operator",
	"priority": 10,
	"documents": [
		("PAN Card", 1, "HR User"),
		("Aadhaar", 1, "HR User"),
		("Medical Fitness Certificate", 1, "HR User"),
	],
	"assets": [("Safety Shoes", "HR User", 1), ("Uniform", "HR User", 2), ("Access Card", "HR User", 1)],
	"tasks": [
		("Collect statutory documents", "HR User", 0, 2, 1, 1),
		("Safety induction and PPE issue", "HR User", 0, 1, 1, 1),
		("Shop-floor login for the production app", "HR User", 1, 2, 2, 0),
		("Assign to shift and line", "HR User", 2, 3, 2, 0),
	],
}

CATCH_ALL_TEMPLATE = {
	"title": "Default Onboarding",
	"department": None,
	"designation": None,
	"priority": 0,
	"documents": [("PAN Card", 1, "HR User"), ("Aadhaar", 1, "HR User")],
	"assets": [("Access Card", "HR User", 1)],
	"tasks": [
		("Collect statutory documents", "HR User", 0, 2, 1, 1),
		("Create email account", "HR User", 1, 2, 2, 0),
		("General induction", "HR User", 2, 5, 3, 0),
	],
}

CLEARANCE_TEMPLATE = {
	"title": "Default Clearance",
	"department": None,
	"designation": None,
	"priority": 0,
	"clearances": [
		("Reporting Manager", "HR User", 1),
		("IT — accounts and devices", "HR User", 1),
		("Finance — dues and settlement", "Accounts User", 1),
		("Admin — access card and keys", "HR User", 1),
		("HR — exit formalities", "HR User", 1),
		("Library / miscellaneous", "HR User", 0),
	],
}


def setup_hr_demo():
	ensure_holiday_list()
	ensure_departments()
	ensure_designations()
	ensure_employees()
	ensure_onboarding_templates()
	ensure_clearance_template()
	frappe.db.commit()
	print_summary()


# ---------------------------------------------------------------------------
def ensure_holiday_list():
	"""The boarding engine needs a holiday list to place task dates on workdays."""
	if frappe.db.exists("Holiday List", HOLIDAY_LIST):
		return

	frappe.get_doc(
		{
			"doctype": "Holiday List",
			"holiday_list_name": HOLIDAY_LIST,
			"from_date": add_days(nowdate(), -365),
			"to_date": add_days(nowdate(), 730),
			"weekly_off": "Sunday",
		}
	).insert(ignore_permissions=True)

	doc = frappe.get_doc("Holiday List", HOLIDAY_LIST)
	doc.get_weekly_off_dates()
	doc.save(ignore_permissions=True)

	for company in frappe.get_all("Company", pluck="name"):
		if not frappe.db.get_value("Company", company, "default_holiday_list"):
			frappe.db.set_value("Company", company, "default_holiday_list", HOLIDAY_LIST)


def ensure_departments():
	for department in DEPARTMENTS:
		full_name = f"{department} - {ABBR}"
		if frappe.db.exists("Department", full_name) or frappe.db.exists("Department", department):
			continue
		frappe.get_doc({"doctype": "Department", "department_name": department, "company": COMPANY}).insert(
			ignore_permissions=True
		)


def department_name(department: str) -> str:
	"""Departments are company-suffixed by ERPNext ("Finance - SF")."""
	suffixed = f"{department} - {ABBR}"
	return suffixed if frappe.db.exists("Department", suffixed) else department


def ensure_designations():
	for designation in DESIGNATIONS:
		if frappe.db.exists("Designation", designation):
			continue
		frappe.get_doc({"doctype": "Designation", "designation_name": designation}).insert(
			ignore_permissions=True
		)


def ensure_employees():
	"""Employees wired into a reporting line, which is what SLA escalation walks."""
	for email, first_name, last_name, designation, department, roles, _reports_to in EMPLOYEES:
		if not frappe.db.exists("User", email):
			frappe.get_doc(
				{
					"doctype": "User",
					"email": email,
					"first_name": first_name,
					"last_name": last_name,
					"send_welcome_email": 0,
					"new_password": PASSWORD,
					"roles": [{"role": role} for role in roles],
				}
			).insert(ignore_permissions=True)

		if frappe.db.exists("Employee", {"user_id": email}):
			continue

		frappe.get_doc(
			{
				"doctype": "Employee",
				"first_name": first_name,
				"last_name": last_name,
				"user_id": email,
				"company": COMPANY,
				"gender": "Other",
				"date_of_birth": "1995-01-01",
				"date_of_joining": add_days(nowdate(), -400),
				"department": department_name(department),
				"designation": designation,
				"holiday_list": HOLIDAY_LIST,
				"status": "Active",
			}
		).insert(ignore_permissions=True)

	relax_hr_self_permissions()

	# Second pass: the manager must exist before anybody can report to them.
	for email, *_rest, reports_to_email in EMPLOYEES:
		if not reports_to_email:
			continue
		employee = frappe.db.get_value("Employee", {"user_id": email}, "name")
		manager = frappe.db.get_value("Employee", {"user_id": reports_to_email}, "name")
		if employee and manager and not frappe.db.get_value("Employee", employee, "reports_to"):
			frappe.db.set_value("Employee", employee, "reports_to", manager)


HR_ROLES = ("HR Manager", "HR User")


def relax_hr_self_permissions():
	"""Let HR staff see other people's records.

	Creating an Employee with a ``user_id`` makes ERPNext add a User Permission
	(Employee -> that one record, applied to all doctypes). That is the right default
	for self-service, but it also means an HR Manager who happens to be an employee
	sees exactly one employee -- their own -- and an HR dashboard that reports "1
	employee" looks broken.

	The Company user permission is deliberately left in place: that is what keeps
	multi-company isolation working.
	"""
	for email, *_rest in EMPLOYEES:
		roles = set(frappe.get_roles(email)) if frappe.db.exists("User", email) else set()
		if not roles.intersection(HR_ROLES):
			continue

		for name in frappe.get_all(
			"User Permission", filters={"user": email, "allow": "Employee"}, pluck="name"
		):
			frappe.delete_doc("User Permission", name, ignore_permissions=True, force=True)


def ensure_onboarding_templates():
	for template in (FINANCE_TEMPLATE, PRODUCTION_TEMPLATE, CATCH_ALL_TEMPLATE):
		if frappe.db.exists("Onboarding Checklist Template", template["title"]):
			continue

		doc = frappe.get_doc(
			{
				"doctype": "Onboarding Checklist Template",
				"title": template["title"],
				"enabled": 1,
				"priority": template["priority"],
				"department": department_name(template["department"]) if template["department"] else None,
				"designation": template["designation"],
				"documents": [
					{"document_name": name, "is_mandatory": mandatory, "responsible_role": role}
					for name, mandatory, role in template["documents"]
				],
				"assets": [
					{"asset_description": name, "responsible_role": role, "quantity": qty}
					for name, role, qty in template["assets"]
				],
				"tasks": [
					{
						"activity_name": name,
						"responsible_role": role,
						"begin_on_day": begin,
						"duration_days": duration,
						"escalate_after_days": sla,
						"required_for_employee_creation": blocks,
					}
					for name, role, begin, duration, sla, blocks in template["tasks"]
				],
			}
		)
		# Frappe fills any field named `company` from the session default; ours is
		# named restrict_to_company, but stay explicit about "all companies".
		doc.restrict_to_company = None
		doc.insert(ignore_permissions=True)
		print(f"Created onboarding template: {doc.name}")


def ensure_clearance_template():
	if frappe.db.exists("Offboarding Clearance Template", CLEARANCE_TEMPLATE["title"]):
		return

	doc = frappe.get_doc(
		{
			"doctype": "Offboarding Clearance Template",
			"title": CLEARANCE_TEMPLATE["title"],
			"enabled": 1,
			"priority": CLEARANCE_TEMPLATE["priority"],
			"clearances": [
				{
					"clearance_area": area,
					"responsible_role": role,
					"is_mandatory": mandatory,
					"status": "Pending",
				}
				for area, role, mandatory in CLEARANCE_TEMPLATE["clearances"]
			],
		}
	)
	doc.restrict_to_company = None
	doc.insert(ignore_permissions=True)
	print(f"Created clearance template: {doc.name}")


def print_summary():
	print("\nHR sample data ready.")
	print("  Departments  :", frappe.get_all("Department", filters={"company": COMPANY}, pluck="name"))
	print("  Designations :", frappe.get_all("Designation", pluck="name"))
	print("  Employees    :")
	for row in frappe.get_all(
		"Employee",
		filters={"company": COMPANY},
		fields=["name", "employee_name", "department", "designation", "reports_to", "user_id"],
	):
		print(f"     {row.name}  {row.employee_name:<20} {row.designation:<22} reports_to={row.reports_to}")
	print("  Onboarding templates:", frappe.get_all("Onboarding Checklist Template", pluck="name"))
	print("  Clearance templates :", frappe.get_all("Offboarding Clearance Template", pluck="name"))
	print(f"  Password for all demo users: {PASSWORD}")


# ---------------------------------------------------------------------------
# factories used by the demo flows and by the tests
# ---------------------------------------------------------------------------
def make_job_applicant(applicant_name: str, email: str, designation: str, department: str) -> str:
	"""Onboarding starts at recruitment: hrms requires a Job Applicant and a Job Offer."""
	applicant = frappe.get_doc(
		{
			"doctype": "Job Applicant",
			"applicant_name": applicant_name,
			"email_id": email,
			"status": "Accepted",
			"designation": designation,
			"department": department_name(department) if department else None,
		}
	)
	applicant.flags.ignore_permissions = True
	applicant.insert()
	return applicant.name


def make_job_offer(job_applicant: str, designation: str, company: str = COMPANY) -> str:
	offer = frappe.get_doc(
		{
			"doctype": "Job Offer",
			"job_applicant": job_applicant,
			"applicant_name": frappe.db.get_value("Job Applicant", job_applicant, "applicant_name"),
			"offer_date": nowdate(),
			"status": "Accepted",
			"designation": designation,
			"company": company,
		}
	)
	offer.flags.ignore_permissions = True
	offer.insert()
	offer.submit()
	return offer.name


def make_onboarding(
	applicant_name: str = "Priya Sharma",
	designation: str = "Senior Accountant",
	department: str = "Finance",
	joining_in_days: int = 15,
	boarding_begins_on: str | None = None,
	submit: bool = True,
	company: str = COMPANY,
):
	"""A complete Employee Onboarding, template-expanded by our hooks."""
	ensure_holiday_list()
	ensure_departments()
	ensure_designations()

	email = f"{applicant_name.split()[0].lower()}.{frappe.generate_hash(length=5)}@applicant.test"
	applicant = make_job_applicant(applicant_name, email, designation, department)
	offer = make_job_offer(applicant, designation, company)

	doc = frappe.get_doc(
		{
			"doctype": "Employee Onboarding",
			"job_applicant": applicant,
			"job_offer": offer,
			"employee_name": applicant_name,
			"company": company,
			"department": department_name(department) if department else None,
			"designation": designation,
			"date_of_joining": add_days(nowdate(), joining_in_days),
			"boarding_begins_on": boarding_begins_on or nowdate(),
			"holiday_list": HOLIDAY_LIST,
			"notify_users_by_email": 0,
		}
	)
	doc.flags.ignore_permissions = True
	doc.insert()
	if submit:
		doc.submit()
	return doc


def make_employee_for_offboarding(
	first_name: str = "Amit",
	designation: str = "Production Operator",
	department: str = "Production",
	company: str = COMPANY,
) -> str:
	"""A fresh active employee, so offboarding tests never fight over one record."""
	ensure_holiday_list()
	ensure_departments()
	ensure_designations()

	employee = frappe.get_doc(
		{
			"doctype": "Employee",
			"first_name": first_name,
			"last_name": frappe.generate_hash(length=5),
			"company": company,
			"gender": "Other",
			"date_of_birth": "1996-05-05",
			"date_of_joining": add_days(nowdate(), -500),
			"department": department_name(department),
			"designation": designation,
			"holiday_list": HOLIDAY_LIST,
			"status": "Active",
		}
	)
	employee.flags.ignore_permissions = True
	employee.insert()
	return employee.name
