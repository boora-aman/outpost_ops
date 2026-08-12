# Copyright (c) 2026, Aman Boora and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document


class HROpsSettings(Document):
	pass


SETTINGS_DOCTYPE = "HR Ops Settings"


def get_setting(fieldname: str) -> int:
	"""Read one switch, falling back to the value declared on the DocType field.

	``frappe.db.get_single_value`` casts a never-saved Single to ``0``, which would
	silently disable every safeguard on a fresh site -- the wrong failure direction.
	"""
	from frappe.utils import cint

	value = frappe.db.get_value(
		"Singles", {"doctype": SETTINGS_DOCTYPE, "field": fieldname}, "value", order_by=None
	)
	if value is None:
		field = frappe.get_meta(SETTINGS_DOCTYPE).get_field(fieldname)
		value = field.default if field else 0
	return cint(value)


def ensure_settings_exist():
	if frappe.db.exists("Singles", {"doctype": SETTINGS_DOCTYPE}):
		return
	doc = frappe.new_doc(SETTINGS_DOCTYPE)
	doc.flags.ignore_permissions = True
	doc.save()
