# Copyright (c) 2026, Aman Boora and contributors
# For license information, please see license.txt

import frappe
from frappe.model.document import Document
from frappe.utils import cint

SETTINGS_DOCTYPE = "Batch Ops Settings"


class BatchOpsSettings(Document):
	pass


def get_setting(fieldname: str) -> int:
	"""Read one switch.

	Falls back to the value declared on the DocType field when the Single has
	never been saved. ``frappe.db.get_single_value`` cannot be used for this: on an
	unsaved Single it casts a missing row to ``0``, which would silently turn every
	safety switch off on a fresh site -- exactly the wrong failure direction.
	"""
	# order_by=None is required: tabSingles has no `modified` column, and
	# get_value sorts by it unless told otherwise.
	value = frappe.db.get_value(
		"Singles", {"doctype": SETTINGS_DOCTYPE, "field": fieldname}, "value", order_by=None
	)

	if value is None:
		field = frappe.get_meta(SETTINGS_DOCTYPE).get_field(fieldname)
		value = field.default if field else 0

	return cint(value)


def ensure_settings_exist():
	"""Materialise the Single with its declared defaults.

	Without this the settings form opens with every checkbox blank, which reads as
	"disabled" to a user even though the code treats them as enabled.
	"""
	if frappe.db.exists("Singles", {"doctype": SETTINGS_DOCTYPE}):
		return

	doc = frappe.new_doc(SETTINGS_DOCTYPE)
	doc.flags.ignore_permissions = True
	doc.save()
