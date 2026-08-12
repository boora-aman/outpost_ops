# Copyright (c) 2026, Aman Boora and contributors
# For license information, please see license.txt
"""Asset capitalization API.

Every entry point re-asserts the ``Asset Manager`` requirement. The document's
``validate`` does too -- twice on purpose: the API guard produces a clean refusal
before any work is done, and the document guard means no other code path (a fixture
import, a background job, another app) can slip past it.
"""

import frappe
from frappe import _
from frappe.utils import flt, nowdate

from outpost_ops.asset_ops.doctype.asset_cost_capitalization.asset_cost_capitalization import (
	get_asset_value,
	get_capitalized_amount,
	require_asset_manager,
)


@frappe.whitelist()
def get_capitalizable_invoice_rows(purchase_invoice: str, company: str | None = None) -> list[dict]:
	"""Rows of a Purchase Invoice whose cost could still be capitalized.

	Fixed-asset rows are excluded (already capital), and each row reports how much
	of it has been used up already.
	"""
	require_asset_manager()
	frappe.has_permission("Purchase Invoice", ptype="read", doc=purchase_invoice, throw=True)

	invoice = frappe.db.get_value(
		"Purchase Invoice", purchase_invoice, ["company", "docstatus"], as_dict=True
	)
	if not invoice or invoice.docstatus != 1:
		frappe.throw(_("Purchase Invoice {0} is not a submitted invoice.").format(purchase_invoice))

	if company and invoice.company != company:
		frappe.throw(
			_("Purchase Invoice {0} belongs to {1}.").format(purchase_invoice, invoice.company),
			frappe.PermissionError,
		)

	rows = frappe.get_all(
		"Purchase Invoice Item",
		filters={"parent": purchase_invoice, "is_fixed_asset": 0},
		fields=["name", "item_code", "item_name", "description", "amount", "expense_account"],
		order_by="idx asc",
	)

	for row in rows:
		row["already_capitalized"] = get_capitalized_amount(purchase_invoice, row["name"])
		row["remaining_amount"] = flt(row["amount"]) - flt(row["already_capitalized"])

	return rows


@frappe.whitelist()
def preview_impact(
	asset: str,
	amount: float,
	finance_book: str | None = None,
) -> dict:
	"""What capitalizing ``amount`` would do, without doing it.

	Read-only: shows the value before and after and the yearly depreciation that
	remains, so the accounting impact can be demonstrated before anything is posted.
	"""
	require_asset_manager()
	frappe.has_permission("Asset", ptype="read", doc=asset, throw=True)

	current = get_asset_value(asset, finance_book)
	unbooked = get_unbooked_schedule(asset, finance_book)
	remaining_periods = len(unbooked)
	remaining_depreciation = sum(flt(row["amount"]) for row in unbooked)

	return {
		"asset": asset,
		"current_asset_value": current,
		"new_asset_value": current + flt(amount),
		"remaining_periods": remaining_periods,
		"remaining_depreciation": remaining_depreciation,
		"depreciation_per_period_now": flt(remaining_depreciation / remaining_periods)
		if remaining_periods
		else 0,
		"depreciation_per_period_after": flt((remaining_depreciation + flt(amount)) / remaining_periods)
		if remaining_periods
		else 0,
		"unbooked_schedule": unbooked,
	}


def get_unbooked_schedule(asset: str, finance_book: str | None = None) -> list[dict]:
	"""Future depreciation rows -- the only ones a capitalization may change."""
	schedules = frappe.get_all(
		"Asset Depreciation Schedule",
		filters={"asset": asset, "docstatus": 1, "status": "Active"},
		fields=["name", "finance_book"],
	)

	rows = []
	for schedule in schedules:
		if finance_book and schedule.finance_book and schedule.finance_book != finance_book:
			continue
		rows.extend(
			frappe.get_all(
				"Depreciation Schedule",
				filters={"parent": schedule.name, "journal_entry": ("is", "not set")},
				fields=["schedule_date", "depreciation_amount as amount"],
				order_by="schedule_date asc",
			)
		)
	return [{"date": str(row["schedule_date"]), "amount": flt(row["amount"])} for row in rows]


@frappe.whitelist()
def capitalize(
	asset: str,
	purchase_invoice: str,
	purchase_invoice_item: str,
	amount: float,
	posting_date: str | None = None,
	expense_account: str | None = None,
	finance_book: str | None = None,
	cost_center: str | None = None,
	remarks: str | None = None,
) -> dict:
	"""Capitalize a cost into an asset.

	The role check is the first thing that happens -- before any document is built --
	so a direct REST call from a user without the role is refused outright rather
	than part-way through.
	"""
	require_asset_manager()

	doc = frappe.get_doc(
		{
			"doctype": "Asset Cost Capitalization",
			"asset": asset,
			"purchase_invoice": purchase_invoice,
			"purchase_invoice_item": purchase_invoice_item,
			"amount": flt(amount),
			"posting_date": posting_date or nowdate(),
			"expense_account": expense_account,
			"finance_book": finance_book,
			"cost_center": cost_center,
			"remarks": remarks,
		}
	)
	doc.insert()
	doc.submit()

	return {
		"name": doc.name,
		"asset": doc.asset,
		"amount": flt(doc.amount),
		"status": doc.status,
		"asset_value_before": flt(doc.current_asset_value),
		"asset_value_after": flt(doc.new_asset_value),
		"asset_value_adjustment": doc.asset_value_adjustment,
		"journal_entry": doc.journal_entry,
	}


@frappe.whitelist()
def reverse(capitalization: str, reason: str | None = None) -> dict:
	"""Cancel a capitalization: reverses the journal entry, the asset value and the
	revised schedule, and writes a second audit entry."""
	require_asset_manager()

	doc = frappe.get_doc("Asset Cost Capitalization", capitalization)
	if reason:
		doc.db_set("remarks", f"{doc.remarks or ''}\nReversal: {reason}".strip())
	doc.cancel()

	return {"name": doc.name, "status": doc.status, "journal_entry": doc.journal_entry}


@frappe.whitelist()
def get_audit_trail(asset: str | None = None, capitalization: str | None = None) -> list[dict]:
	"""The audit log, filtered. Read-only for everyone by design."""
	filters = {}
	if asset:
		filters["asset"] = asset
	if capitalization:
		filters["capitalization"] = capitalization

	return frappe.get_list(
		"Asset Capitalization Audit Log",
		filters=filters,
		fields=[
			"name",
			"action",
			"capitalization",
			"asset",
			"company",
			"performed_by",
			"performed_at",
			"amount",
			"purchase_invoice",
			"expense_account",
			"asset_value_before",
			"asset_value_after",
			"journal_entry",
			"remarks",
		],
		order_by="performed_at desc",
		ignore_permissions=False,
	)
