# Copyright (c) 2026, Aman Boora and contributors
# For license information, please see license.txt
"""Role permissions this app needs on standard DocTypes.

Standard ERPNext grants ``Batch`` only to *Item Manager*. That is fine while
batches are a by-product of a stock transaction, but this app hands the batch
number to shop-floor staff *before* production so it can be printed on a label --
and a Manufacturing User who cannot read Batch cannot see the number they are
supposed to print.

So we grant read-only access, as ``Custom DocPerm`` rows (never by editing
ERPNext's own DocType), created idempotently on install and migrate.
"""

import frappe
from frappe.permissions import add_permission, update_permission_property

# (doctype, role) -> read only
READ_ONLY_GRANTS = [
	("Batch", "Manufacturing User"),
	("Batch", "Manufacturing Manager"),
	("Batch", "Stock User"),
]


def ensure_role_permissions():
	for doctype, role in READ_ONLY_GRANTS:
		if not frappe.db.exists("DocType", doctype) or not frappe.db.exists("Role", role):
			continue

		existing = frappe.db.get_value(
			"Custom DocPerm", {"parent": doctype, "role": role, "permlevel": 0, "if_owner": 0}, "name"
		)
		if existing:
			continue

		add_permission(doctype, role, permlevel=0, ptype="read")
		# Reports and print are part of "can look at a batch label".
		update_permission_property(doctype, role, 0, "report", 1)
		update_permission_property(doctype, role, 0, "print", 1)
