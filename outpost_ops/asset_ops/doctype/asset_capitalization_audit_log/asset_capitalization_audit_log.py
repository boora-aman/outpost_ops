# Copyright (c) 2026, Aman Boora and contributors
# For license information, please see license.txt

import json

import frappe
from frappe.model.document import Document
from frappe.utils import flt, now_datetime


class AssetCapitalizationAuditLog(Document):
	"""Append-only. Written by the capitalization flow, never by a user."""

	pass


def write_log(capitalization, action: str, before: dict, after: dict, remarks: str | None = None) -> str:
	"""Record one capitalization or reversal.

	Inserted with ``ignore_permissions`` on purpose: the log must be written even
	though nobody -- not even the Asset Manager -- has write access to it. The user
	is recorded from the session, not from an argument, so a caller cannot log the
	action under somebody else's name.
	"""
	log = frappe.get_doc(
		{
			"doctype": "Asset Capitalization Audit Log",
			"action": action,
			"capitalization": capitalization.name,
			"asset": capitalization.asset,
			"company": capitalization.company,
			"performed_by": frappe.session.user,
			"performed_at": now_datetime(),
			"amount": flt(capitalization.amount),
			"purchase_invoice": capitalization.purchase_invoice,
			"purchase_invoice_item": capitalization.purchase_invoice_item,
			"expense_account": capitalization.expense_account,
			"asset_value_before": flt(before.get("asset_value")),
			"asset_value_after": flt(after.get("asset_value")),
			"asset_value_adjustment": capitalization.asset_value_adjustment,
			"journal_entry": capitalization.journal_entry,
			"remarks": remarks or capitalization.remarks,
			"details": json.dumps({"before": before, "after": after}, indent=2, default=str),
		}
	)
	log.flags.ignore_permissions = True
	log.insert()
	return log.name
