# Copyright (c) 2026, Aman Boora and contributors
# For license information, please see license.txt
"""Batch guards for every non-manufacturing stock document.

Same two rules as on the Stock Entry -- a batch may not cross company borders,
and a batch that only exists as a printed label may not move stock -- applied
here to Delivery Note, Sales Invoice, Purchase Receipt, Purchase Invoice and
Stock Reconciliation.
"""

from outpost_ops.batch_ops.events.stock_entry import (
	validate_batches_against_company,
	validate_no_provisional_consumption,
)


def validate_batches(doc, method=None):
	validate_batches_against_company(doc)
	validate_no_provisional_consumption(doc)
