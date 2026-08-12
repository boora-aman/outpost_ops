# Copyright (c) 2026, Aman Boora and contributors
# For license information, please see license.txt
"""Company isolation, enforced in the database query rather than in the UI.

``get_permission_query_conditions`` appends a WHERE clause to *every* read of the
doctype for that user -- list view, report, link-field search, ``/api/resource``
call and ``frappe.get_all`` alike. Hiding a column or a button would stop nobody
with a terminal; a query condition stops everybody.

Reads are filtered here; writes are refused by the document-level validations in
``outpost_ops.batch_ops.events.stock_entry`` and by ``has_permission`` below.
Both halves are needed: a user could otherwise name a batch they cannot see.
"""

import frappe
from frappe.permissions import get_allowed_docs_for_doctype, get_user_permissions


def get_allowed_companies(user: str | None = None) -> list[str]:
	"""Companies this user is restricted to, or [] meaning "not restricted"."""
	user = user or frappe.session.user
	permissions = get_user_permissions(user)
	return get_allowed_docs_for_doctype(permissions.get("Company", []), "Company") or []


def _company_condition(table: str, fieldname: str, user: str | None = None) -> str:
	companies = get_allowed_companies(user)
	if not companies:
		return ""

	quoted = ", ".join(frappe.db.escape(company) for company in companies)
	# A blank company is left visible on purpose: batches created by plain ERPNext
	# (outside our production flow) have none, and hiding them would break stock
	# screens that have nothing to do with this app.
	return f"(ifnull(`{table}`.`{fieldname}`, '') = '' or `{table}`.`{fieldname}` in ({quoted}))"


def batch_query_conditions(user: str | None = None) -> str:
	"""Batches created under Company A stay invisible to a Company B user."""
	return _company_condition("tabBatch", "custom_company", user)


def production_batch_assignment_query_conditions(user: str | None = None) -> str:
	return _company_condition("tabProduction Batch Assignment", "company", user)


def asset_cost_capitalization_query_conditions(user: str | None = None) -> str:
	"""Capitalizations of Company A stay invisible to a Company B user."""
	return _company_condition("tabAsset Cost Capitalization", "company", user)


def asset_capitalization_audit_log_query_conditions(user: str | None = None) -> str:
	"""The audit trail is company-scoped too -- otherwise the log leaks what the
	documents themselves hide."""
	return _company_condition("tabAsset Capitalization Audit Log", "company", user)


def employee_offboarding_query_conditions(user: str | None = None) -> str:
	return _company_condition("tabEmployee Offboarding", "company", user)


def batch_has_permission(doc, ptype: str | None = None, user: str | None = None) -> bool:
	"""Second gate, for the single-document path.

	``get_permission_query_conditions`` cannot help when a user asks for one batch
	by name (``/api/resource/Batch/MJ-0001``), so the same rule is applied here.
	"""
	company = doc.get("custom_company")
	if not company:
		return True

	companies = get_allowed_companies(user)
	if not companies:
		return True

	return company in companies
