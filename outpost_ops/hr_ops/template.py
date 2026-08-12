# Copyright (c) 2026, Aman Boora and contributors
# For license information, please see license.txt
"""Template matching on Department + Designation.

Shared by the onboarding checklist and the offboarding clearance matrix so both
halves of the employee lifecycle behave identically -- one mental model for HR
instead of two similar-but-different ones.

Why this exists at all: hrms's own ``Employee Onboarding Template`` keys off
*Designation* (and Employee Grade) only. A Senior Accountant in Finance needs
Tally access and a salary-account form; a Senior Accountant in Projects needs
site-visit insurance and a project-tool licence. With designation-only templates
that has to be expressed either as one bloated checklist full of irrelevant rows,
or as code branching on department -- which the requirement explicitly forbids
("configurable without code changes ... not hardcoded per role").
"""

import frappe
from frappe.utils import cint

# How specific a match is, used to rank templates that share a priority.
SPECIFICITY_DEPARTMENT_AND_DESIGNATION = 4
SPECIFICITY_DESIGNATION = 3
SPECIFICITY_DEPARTMENT = 2
SPECIFICITY_CATCH_ALL = 1


def pick_template(
	doctype: str,
	department: str | None,
	designation: str | None,
	company: str | None = None,
) -> str | None:
	"""Return the name of the best-matching enabled template, or None.

	Ranking, highest first:

	1. explicit ``priority`` on the template
	2. specificity -- department+designation, then designation, then department,
	   then the catch-all
	3. a company-specific template over a company-agnostic one
	"""
	templates = frappe.get_all(
		doctype,
		filters={"enabled": 1},
		fields=["name", "department", "designation", "restrict_to_company", "priority"],
	)

	candidates = []
	for template in templates:
		if template.restrict_to_company and company and template.restrict_to_company != company:
			continue
		if template.department and template.department != department:
			continue
		if template.designation and template.designation != designation:
			continue
		candidates.append((score(template), template))

	if not candidates:
		return None

	candidates.sort(key=lambda pair: (pair[0][0], pair[0][1], pair[0][2], pair[1].name), reverse=True)
	return candidates[0][1].name


def score(template) -> tuple[int, int, int]:
	if template.department and template.designation:
		specificity = SPECIFICITY_DEPARTMENT_AND_DESIGNATION
	elif template.designation:
		specificity = SPECIFICITY_DESIGNATION
	elif template.department:
		specificity = SPECIFICITY_DEPARTMENT
	else:
		specificity = SPECIFICITY_CATCH_ALL

	return (cint(template.priority), specificity, 1 if template.restrict_to_company else 0)


@frappe.whitelist()
def get_matching_template(
	doctype: str,
	department: str | None = None,
	designation: str | None = None,
	company: str | None = None,
) -> dict:
	"""Which template would apply, and why -- for the form and for support calls."""
	if doctype not in ("Onboarding Checklist Template", "Offboarding Clearance Template"):
		frappe.throw(frappe._("Unsupported template type: {0}").format(doctype))

	frappe.has_permission(doctype, ptype="read", throw=True)
	name = pick_template(doctype, department, designation, company)

	return {
		"template": name,
		"department": department,
		"designation": designation,
		"company": company,
	}
