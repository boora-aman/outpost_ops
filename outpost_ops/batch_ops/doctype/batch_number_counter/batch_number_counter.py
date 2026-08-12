# Copyright (c) 2026, Aman Boora and contributors
# For license information, please see license.txt

from frappe.model.document import Document


class BatchNumberCounter(Document):
	"""Running serial per reset-scope.

	Never edited by hand. Written only by
	``outpost_ops.batch_ops.batch_number.issue_batch_id`` while the row is
	locked, so two concurrent callers can never read the same ``last_value``.
	"""

	pass
