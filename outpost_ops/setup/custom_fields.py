# Copyright (c) 2026, Aman Boora and contributors
# For license information, please see license.txt
"""Custom fields this app adds to standard DocTypes.

Created idempotently from ``after_install`` and ``after_migrate``, so a fresh
bench and an upgraded bench end up identical and nothing has to be clicked by
hand during setup.

Why ``Batch`` needs a company field at all: standard ERPNext treats batches as
global masters (they hang off an Item, and Items are shared between companies),
and company separation happens at the Warehouse level instead. That is fine while
batches only exist as a by-product of a stock transaction, but we mint them
*before* any stock movement -- so for the pre-production window there is no
warehouse to infer the company from. The field below is what the isolation rules
in ``outpost_ops.utils.permissions`` key off.
"""

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

CUSTOM_FIELDS = {
	"Batch": [
		{
			"fieldname": "custom_outpost_section",
			"fieldtype": "Section Break",
			"label": "Production Traceability",
			"insert_after": "reference_name",
			"collapsible": 0,
		},
		{
			"fieldname": "custom_company",
			"fieldtype": "Link",
			"label": "Company",
			"options": "Company",
			"insert_after": "custom_outpost_section",
			"read_only": 1,
			"in_standard_filter": 1,
			"description": "Set when the batch is reserved for production. Batches are visible only inside their own company.",
		},
		{
			"fieldname": "custom_batch_state",
			"fieldtype": "Select",
			"label": "Batch State",
			"options": "\nProvisional\nProduced\nCancelled",
			"insert_after": "custom_company",
			"read_only": 1,
			"in_standard_filter": 1,
			"description": "Provisional = number reserved for a label, no stock yet. Such a batch cannot be picked in outward transactions.",
		},
		{
			"fieldname": "custom_column_break_outpost",
			"fieldtype": "Column Break",
			"insert_after": "custom_batch_state",
		},
		{
			"fieldname": "custom_work_order",
			"fieldtype": "Link",
			"label": "Work Order",
			"options": "Work Order",
			"insert_after": "custom_column_break_outpost",
			"read_only": 1,
		},
		{
			"fieldname": "custom_production_batch_assignment",
			"fieldtype": "Link",
			"label": "Production Batch Assignment",
			"options": "Production Batch Assignment",
			"insert_after": "custom_work_order",
			"read_only": 1,
		},
	],
}


HR_CUSTOM_FIELDS = {
	# The standard Employee Onboarding keeps activities but has nowhere to record
	# which documents must be collected or which assets issued -- both of which the
	# requirement lists as onboarding fields.
	"Employee Onboarding": [
		{
			"fieldname": "custom_checklist_section",
			"fieldtype": "Section Break",
			"label": "Checklist",
			"insert_after": "activities",
		},
		{
			"fieldname": "custom_checklist_template",
			"fieldtype": "Link",
			"label": "Checklist Template",
			"options": "Onboarding Checklist Template",
			"insert_after": "custom_checklist_section",
			"description": "Matched from Department + Designation on save. Set it explicitly to override the match.",
		},
		{
			"fieldname": "custom_required_documents",
			"fieldtype": "Table",
			"label": "Required Documents",
			"options": "Onboarding Document Requirement",
			"insert_after": "custom_checklist_template",
		},
		{
			"fieldname": "custom_assets_required",
			"fieldtype": "Table",
			"label": "Assets Required",
			"options": "Onboarding Asset Requirement",
			"insert_after": "custom_required_documents",
		},
	],
	# The escalation job works from Tasks, so the SLA and the boarding reference have
	# to travel with the Task -- see hr_ops/escalation.py.
	"Task": [
		{
			"fieldname": "custom_boarding_section",
			"fieldtype": "Section Break",
			"label": "Boarding SLA",
			"insert_after": "task_weight",
			"collapsible": 1,
		},
		{
			"fieldname": "custom_escalate_after_days",
			"fieldtype": "Int",
			"label": "Escalate After (Days)",
			"insert_after": "custom_boarding_section",
			"description": "Days past the due date before the owner's manager is notified.",
		},
		{
			"fieldname": "custom_boarding_doctype",
			"fieldtype": "Link",
			"label": "Boarding Document Type",
			"options": "DocType",
			"insert_after": "custom_escalate_after_days",
			"read_only": 1,
		},
		{
			"fieldname": "custom_boarding_name",
			"fieldtype": "Dynamic Link",
			"label": "Boarding Document",
			"options": "custom_boarding_doctype",
			"insert_after": "custom_boarding_doctype",
			"read_only": 1,
			"search_index": 1,
		},
		{
			"fieldname": "custom_column_break_boarding",
			"fieldtype": "Column Break",
			"insert_after": "custom_boarding_name",
		},
		{
			"fieldname": "custom_escalated_on",
			"fieldtype": "Datetime",
			"label": "Escalated On",
			"insert_after": "custom_column_break_boarding",
			"read_only": 1,
		},
		{
			"fieldname": "custom_escalated_to",
			"fieldtype": "Link",
			"label": "Escalated To",
			"options": "User",
			"insert_after": "custom_escalated_on",
			"read_only": 1,
		},
	],
}


# ---------------------------------------------------------------------------
# Compatibility shims
# ---------------------------------------------------------------------------
# Not features -- these paper over a version skew between the installed apps.
#
# erpnext 15.119.0 queries `Contact.is_billing_contact` in
# `erpnext/accounts/party.py::get_party_contact`, but that field does not exist in
# frappe version-15 (checked up to 15.118.0, and it is absent from contact.json).
# The result is a hard SQL error -- "Unknown column 'tabContact.is_billing_contact'"
# -- on any Purchase/Sales Invoice for a party that has contacts, which is how it
# surfaced here while creating the freight invoice for the asset demo.
#
# Adding the field as a Custom Field restores the column with a harmless default of
# 0. The proper fix is to align the app versions; this keeps a working bench in the
# meantime and disappears on its own once frappe ships the field, because
# `create_custom_fields` skips a fieldname that already exists as a standard field.
COMPAT_FIELDS = {
	"Contact": [
		{
			"fieldname": "is_billing_contact",
			"fieldtype": "Check",
			"label": "Is Billing Contact",
			"insert_after": "is_primary_contact",
			"default": "0",
			"description": "Compatibility field required by ERPNext 15.119+ when running on Frappe 15.118 or older.",
		},
	],
}


def missing_standard_field(doctype: str, fieldname: str) -> bool:
	"""True if the framework itself does not define this field."""
	meta = frappe.get_meta(doctype)
	field = meta.get_field(fieldname)
	return not field or bool(field.get("is_custom_field"))


def create_compat_fields():
	needed = {}
	for doctype, fields in COMPAT_FIELDS.items():
		if not frappe.db.exists("DocType", doctype):
			continue
		pending = [f for f in fields if missing_standard_field(doctype, f["fieldname"])]
		if pending:
			needed[doctype] = pending

	if needed:
		create_custom_fields(needed, ignore_validate=True)


def create_all_custom_fields():
	create_custom_fields(CUSTOM_FIELDS, ignore_validate=True)
	create_hr_custom_fields()
	create_compat_fields()
	frappe.clear_cache()


def create_hr_custom_fields():
	"""HR fields, skipped when hrms is not installed on the site."""
	available = {
		doctype: fields
		for doctype, fields in HR_CUSTOM_FIELDS.items()
		if frappe.db.exists("DocType", doctype)
	}
	if available:
		create_custom_fields(available, ignore_validate=True)
