# Copyright (c) 2026, Aman Boora and contributors
# For license information, please see license.txt

import frappe

from outpost_ops.batch_ops.doctype.batch_ops_settings.batch_ops_settings import ensure_settings_exist
from outpost_ops.hr_ops.doctype.hr_ops_settings.hr_ops_settings import (
	ensure_settings_exist as ensure_hr_settings_exist,
)
from outpost_ops.setup.custom_fields import create_all_custom_fields
from outpost_ops.setup.hr_workspace import create_hr_workspace
from outpost_ops.setup.permissions import ensure_role_permissions
from outpost_ops.setup.print_formats import create_batch_label_print_format
from outpost_ops.setup.roles import ensure_roles

REJECTION_REASONS = [
	("Bottle Damage", "Cracked, chipped or deformed container"),
	("Fill Level Out of Spec", "Under-filled or over-filled beyond tolerance"),
	("Label Misprint", "Label missing, skewed or unreadable"),
	("Seal Failure", "Cap or induction seal did not hold"),
	("Contamination", "Foreign matter or off-colour detected"),
	("Other", "Explain in remarks"),
]

DEFAULT_NUMBERING_RULE = {
	"doctype": "Batch Numbering Setting",
	"title": "Default Production Batch Numbering",
	"enabled": 1,
	"priority": 0,
	"applies_to": "All Items",
	"batch_format": "{ITEM}-{YY}{MM}{DD}-{####}",
	"reset_counter_on": "Never",
	"start_from": 1,
}


def after_install():
	ensure_roles()
	create_all_custom_fields()
	create_default_numbering_rule()
	ensure_settings_exist()
	ensure_hr_settings_exist()
	ensure_role_permissions()
	create_batch_label_print_format()
	create_rejection_reasons()
	create_hr_workspace()


def after_migrate():
	"""Re-assert customizations after every migrate, so an upgraded bench matches
	a freshly installed one."""
	ensure_roles()
	create_all_custom_fields()
	create_default_numbering_rule()
	ensure_settings_exist()
	ensure_hr_settings_exist()
	ensure_role_permissions()
	create_batch_label_print_format()
	create_rejection_reasons()
	create_hr_workspace()


def create_default_numbering_rule():
	"""A catch-all rule with the lowest priority.

	Guarantees batch numbering works out of the box; any rule the client adds for
	a specific item or item group outranks it.
	"""
	if frappe.db.exists("Batch Numbering Setting", DEFAULT_NUMBERING_RULE["title"]):
		return

	doc = frappe.get_doc(DEFAULT_NUMBERING_RULE)
	# Frappe fills Link fields named `company` from the session's default company.
	# The catch-all rule must stay company-agnostic, so clear it explicitly.
	doc.company = None
	doc.insert(ignore_permissions=True)


def create_rejection_reasons():
	"""Seed the rejection-reason master.

	A starting list so the shop floor is usable on day one; the client adds or
	disables reasons from the UI without touching code.
	"""
	for reason, description in REJECTION_REASONS:
		if frappe.db.exists("Production Rejection Reason", reason):
			continue

		frappe.get_doc(
			{
				"doctype": "Production Rejection Reason",
				"reason": reason,
				"description": description,
				"enabled": 1,
			}
		).insert(ignore_permissions=True)
