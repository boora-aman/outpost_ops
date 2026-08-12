# Copyright (c) 2026, Aman Boora and contributors
# For license information, please see license.txt
"""Collect every batch a transaction touches.

ERPNext v15 can carry a batch in two shapes on the same child row:

* the legacy fields (``batch_no``), used when ``use_serial_batch_fields`` is set,
* a ``Serial and Batch Bundle`` document, whose ``entries`` child table lists
  batch/serial numbers with their quantities.

Any rule about batches must look at both, otherwise it is trivially bypassed by
switching input style. Everything in this module is read-only.
"""

import frappe

# (doctype, child table fieldname) pairs that can hold batches.
BATCH_BEARING_TABLES = {
	"Stock Entry": ["items"],
	"Delivery Note": ["items", "packed_items"],
	"Sales Invoice": ["items", "packed_items"],
	"Purchase Receipt": ["items"],
	"Purchase Invoice": ["items"],
	"Stock Reconciliation": ["items"],
}


def iter_batch_rows(doc):
	"""Yield ``(row, batch_no)`` for every batch referenced by ``doc``.

	A row using a bundle yields once per distinct batch inside the bundle.
	"""
	for table_field in BATCH_BEARING_TABLES.get(doc.doctype, ["items"]):
		for row in doc.get(table_field) or []:
			seen = set()

			batch_no = row.get("batch_no")
			if batch_no:
				seen.add(batch_no)
				yield row, batch_no

			bundle = row.get("serial_and_batch_bundle")
			if not bundle:
				continue

			for entry_batch in get_bundle_batches(bundle):
				if entry_batch and entry_batch not in seen:
					seen.add(entry_batch)
					yield row, entry_batch


def get_bundle_batches(bundle: str) -> list[str]:
	"""Distinct batch numbers inside a Serial and Batch Bundle."""
	return frappe.get_all(
		"Serial and Batch Entry",
		filters={"parent": bundle, "parenttype": "Serial and Batch Bundle"},
		pluck="batch_no",
		distinct=True,
	)


def get_batch_meta(batch_nos: list[str]) -> dict[str, dict]:
	"""One query for the batch attributes our rules need."""
	if not batch_nos:
		return {}

	rows = frappe.get_all(
		"Batch",
		filters={"name": ("in", list(set(batch_nos)))},
		fields=[
			"name",
			"item",
			"disabled",
			"custom_company",
			"custom_batch_state",
			"custom_work_order",
			"custom_production_batch_assignment",
		],
	)
	return {row.name: row for row in rows}
