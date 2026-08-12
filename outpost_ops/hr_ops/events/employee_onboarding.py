# Copyright (c) 2026, Aman Boora and contributors
# For license information, please see license.txt
"""Make the standard Employee Onboarding data-driven.

Two hooks, both additive -- hrms keeps creating the Project, the Tasks and the
assignments, and keeps gating employee creation on the flagged activities:

``validate``
    Expand the matching Department + Designation template into the standard
    ``activities`` table, plus our documents and assets tables.

``on_submit``
    Stamp each created Task with its SLA, so the escalation job knows when it is
    late and who to tell. The Tasks only exist after hrms has created them, which
    is why this cannot happen at validate time.
"""

import frappe
from frappe import _
from frappe.utils import cint

from outpost_ops.hr_ops.doctype.hr_ops_settings.hr_ops_settings import get_setting
from outpost_ops.hr_ops.template import pick_template

TEMPLATE_DOCTYPE = "Onboarding Checklist Template"


def validate(doc, method=None):
	if not get_setting("apply_checklist_template"):
		return

	template = resolve_template(doc)
	if not template:
		return

	doc.custom_checklist_template = template
	apply_template(doc, template)


def resolve_template(doc) -> str | None:
	"""An explicitly chosen template always wins over the matched one."""
	if doc.get("custom_checklist_template"):
		return doc.custom_checklist_template

	return pick_template(TEMPLATE_DOCTYPE, doc.get("department"), doc.get("designation"), doc.get("company"))


def apply_template(doc, template_name: str):
	"""Copy the template into the document, without clobbering hand edits.

	Only empty tables are filled. Once HR has adjusted an activity or ticked a
	received document, re-saving must not throw that away -- a template is a
	starting point, not a straitjacket.
	"""
	template = frappe.get_cached_doc(TEMPLATE_DOCTYPE, template_name)

	if not doc.get("activities"):
		for row in template.tasks:
			doc.append(
				"activities",
				{
					"activity_name": row.activity_name,
					"role": row.responsible_role,
					"user": row.responsible_user,
					"begin_on": cint(row.begin_on_day),
					"duration": cint(row.duration_days) or 1,
					"required_for_employee_creation": cint(row.required_for_employee_creation),
					"description": row.description,
				},
			)

	if not doc.get("custom_required_documents"):
		for row in template.documents:
			doc.append(
				"custom_required_documents",
				{
					"document_name": row.document_name,
					"is_mandatory": row.is_mandatory,
					"responsible_role": row.responsible_role,
				},
			)

	if not doc.get("custom_assets_required"):
		for row in template.assets:
			doc.append(
				"custom_assets_required",
				{
					"asset_description": row.asset_description,
					"item": row.item,
					"quantity": row.quantity,
					"responsible_role": row.responsible_role,
				},
			)


def on_submit(doc, method=None):
	stamp_task_slas(doc)


def stamp_task_slas(doc):
	"""Write the SLA and the boarding reference onto each Task.

	The SLA lives on the template row, but the escalation job works from Tasks --
	so the number has to travel with the Task. Without this the template's
	"escalate after 4 days" would be forgotten the moment the activity became a
	Task.
	"""
	template = doc.get("custom_checklist_template")
	sla_by_activity = {}

	if template and frappe.db.exists(TEMPLATE_DOCTYPE, template):
		sla_by_activity = {
			row.activity_name: cint(row.escalate_after_days)
			for row in frappe.get_cached_doc(TEMPLATE_DOCTYPE, template).tasks
		}

	default_sla = get_setting("default_sla_days")

	for activity in doc.get("activities") or []:
		if not activity.task:
			continue

		frappe.db.set_value(
			"Task",
			activity.task,
			{
				"custom_escalate_after_days": sla_by_activity.get(activity.activity_name) or default_sla,
				"custom_boarding_doctype": doc.doctype,
				"custom_boarding_name": doc.name,
			},
			update_modified=False,
		)


# ---------------------------------------------------------------------------
# Employee Separation shares the boarding engine, so it shares these hooks.
# ---------------------------------------------------------------------------
def separation_on_submit(doc, method=None):
	stamp_task_slas(doc)


@frappe.whitelist()
def get_checklist_preview(
	department: str | None = None, designation: str | None = None, company: str | None = None
) -> dict:
	"""What the checklist would contain -- shown on the form before submitting."""
	frappe.has_permission("Employee Onboarding", ptype="read", throw=True)

	template = pick_template(TEMPLATE_DOCTYPE, department, designation, company)
	if not template:
		return {"template": None, "documents": [], "assets": [], "tasks": []}

	doc = frappe.get_cached_doc(TEMPLATE_DOCTYPE, template)
	return {
		"template": template,
		"documents": [
			{"document_name": row.document_name, "is_mandatory": row.is_mandatory} for row in doc.documents
		],
		"assets": [
			{"asset_description": row.asset_description, "quantity": row.quantity} for row in doc.assets
		],
		"tasks": [
			{
				"activity_name": row.activity_name,
				"responsible_role": row.responsible_role,
				"duration_days": row.duration_days,
				"escalate_after_days": row.escalate_after_days,
				"required_for_employee_creation": row.required_for_employee_creation,
			}
			for row in doc.tasks
		],
	}
