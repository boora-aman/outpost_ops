# Copyright (c) 2026, Aman Boora and contributors
# For license information, please see license.txt
"""Roles this app introduces.

``Asset Manager`` does **not** exist in ERPNext v15 -- asset permissions there are
granted to Accounts User / Accounts Manager / System Manager. The requirement names
that role explicitly as the only one allowed to capitalize a cost into an asset, so
the app creates it on install rather than assuming a role that would silently never
match anybody (which would make ``only_for`` refuse *everyone* except Administrator
and look like a working restriction).
"""

import frappe

ROLES = [
	{
		"role_name": "Asset Manager",
		"desk_access": 1,
		"description": "May capitalize costs into an existing asset and reverse such capitalizations.",
	},
]


def ensure_roles():
	for role in ROLES:
		if frappe.db.exists("Role", role["role_name"]):
			continue

		frappe.get_doc({"doctype": "Role", **role}).insert(ignore_permissions=True)
