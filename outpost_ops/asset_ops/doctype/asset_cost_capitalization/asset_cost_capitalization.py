# Copyright (c) 2026, Aman Boora and contributors
# For license information, please see license.txt
"""Capitalize a cost that was already expensed into an existing asset.

The scenario: an asset is bought for 1,000,000 and later a 40,000 freight bill
arrives on its own Purchase Invoice and is booked to a freight *expense* account.
Two things are now wrong -- the P&L carries an expense that belongs in the balance
sheet, and the asset is understated by 40,000, so every remaining depreciation
charge is too low.

The correction is one balanced entry plus a rebuilt schedule::

    Dr  Fixed Asset (asset category's account)   40,000
    Cr  Freight Expense (the original account)   40,000

    asset value 800,000 -> 840,000  (after 2 years of depreciation)
    remaining depreciation recalculated over the *remaining* life;
    periods already booked are never touched.

Why this document wraps ``Asset Value Adjustment`` rather than posting its own
journal entry: AVA already does exactly this -- it books the entry against the
asset category's fixed-asset account and the ``difference_account`` we hand it,
then calls ERPNext's own
``make_new_active_asset_depr_schedules_and_cancel_current_ones`` to revise the
remaining schedule (handling finance books, salvage value, leap years, mid-period
proration and already-booked entries). Re-implementing that would mean
re-implementing depreciation. This document adds what AVA has no opinion about:

* which invoice row the money came from, and that it can only be used once,
* that only an ``Asset Manager`` may do it -- enforced server-side,
* an immutable audit trail of every capitalization and reversal.

Note on ERPNext's similarly-named ``Asset Capitalization``: that doctype composes a
*new* asset out of stock/service/asset items at the time of capitalization. It is
the wrong tool for retro-fitting a cost onto an asset that already exists and has
been depreciating.
"""

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt, getdate

from outpost_ops.asset_ops.doctype.asset_capitalization_audit_log.asset_capitalization_audit_log import (
	write_log,
)

CAPITALIZATION_ROLE = "Asset Manager"

# Asset states that may still receive a cost.
BLOCKED_ASSET_STATUS = ("Draft", "Cancelled", "Scrapped", "Sold", "Capitalized")


def require_asset_manager():
	"""The role gate, enforced server-side.

	Applied in the document's ``validate``/``on_cancel`` *and* at the top of every
	whitelisted method -- hiding a button stops nobody with a terminal, and the
	requirement is explicit that a direct API call must be refused too.

	``frappe.only_for`` is not used: it raises ``PermissionError`` with an empty
	message, so a REST caller gets a bare 403 with nothing to act on. The
	requirement asks for a clear message, so we raise one -- while keeping the
	exception type ``PermissionError`` so clients can still branch on it.
	"""
	if CAPITALIZATION_ROLE in frappe.get_roles():
		return

	frappe.throw(
		_("Only a user with the {0} role may capitalize a cost into an asset or reverse one.").format(
			frappe.bold(_(CAPITALIZATION_ROLE))
		)
		+ "<br>"
		+ _("You are signed in as {0}.").format(frappe.bold(frappe.session.user)),
		frappe.PermissionError,
		title=_("Not Permitted"),
	)


class AssetCostCapitalization(Document):
	# ------------------------------------------------------------------
	# validation
	# ------------------------------------------------------------------
	def validate(self):
		self.validate_role()
		self.validate_asset()
		self.validate_invoice_row()
		self.validate_amount()
		self.validate_dates()
		self.set_values()

		if self.docstatus == 0:
			self.status = "Draft"

	def validate_role(self):
		require_asset_manager()

	def validate_asset(self):
		asset = frappe.db.get_value(
			"Asset",
			self.asset,
			["docstatus", "status", "company", "asset_category", "cost_center", "purchase_date"],
			as_dict=True,
		)
		if not asset:
			frappe.throw(_("Asset {0} does not exist.").format(self.asset))

		if asset.docstatus != 1:
			frappe.throw(
				_("Asset {0} is not submitted.").format(frappe.bold(self.asset)),
				title=_("Asset Not Active"),
			)

		if asset.status in BLOCKED_ASSET_STATUS:
			frappe.throw(
				_("Asset {0} is {1}. No further cost can be capitalized into it.").format(
					frappe.bold(self.asset), frappe.bold(_(asset.status))
				),
				title=_("Asset Not Active"),
			)

		# Company follows the asset, never the session.
		self.company = asset.company
		self.asset_category = asset.asset_category
		if not self.cost_center:
			self.cost_center = asset.cost_center

	def validate_invoice_row(self):
		invoice = frappe.db.get_value(
			"Purchase Invoice",
			self.purchase_invoice,
			["docstatus", "company", "posting_date"],
			as_dict=True,
		)
		if not invoice:
			frappe.throw(_("Purchase Invoice {0} does not exist.").format(self.purchase_invoice))

		if invoice.docstatus != 1:
			frappe.throw(
				_("Purchase Invoice {0} is not submitted, so nothing has been booked yet.").format(
					frappe.bold(self.purchase_invoice)
				)
			)

		if invoice.company != self.company:
			frappe.throw(
				_("Purchase Invoice {0} belongs to {1}, but the asset belongs to {2}.").format(
					frappe.bold(self.purchase_invoice),
					frappe.bold(invoice.company),
					frappe.bold(self.company),
				),
				title=_("Cross Company"),
			)

		row = frappe.db.get_value(
			"Purchase Invoice Item",
			{"name": self.purchase_invoice_item, "parent": self.purchase_invoice},
			["name", "item_code", "description", "amount", "expense_account", "is_fixed_asset"],
			as_dict=True,
		)
		if not row:
			frappe.throw(
				_("Row {0} does not belong to Purchase Invoice {1}.").format(
					self.purchase_invoice_item, self.purchase_invoice
				)
			)

		if row.is_fixed_asset:
			frappe.throw(
				_("Row {0} is already a fixed-asset line, so its cost is capitalized already.").format(
					frappe.bold(row.item_code or self.purchase_invoice_item)
				),
				title=_("Nothing To Capitalize"),
			)

		self.invoice_item_code = row.item_code
		self.invoice_item_description = row.description
		self.invoice_amount = flt(row.amount)
		if not self.expense_account:
			self.expense_account = row.expense_account

		self.validate_expense_account(row)

	def validate_expense_account(self, row):
		"""The credit must land on the account that was actually debited.

		Otherwise the original expense stays in the P&L and the "correction" just
		moves money between two unrelated accounts.
		"""
		if self.expense_account != row.expense_account:
			frappe.throw(
				_("The cost was booked to {0}, so that is the account which must be credited back.").format(
					frappe.bold(row.expense_account)
				)
				+ "<br>"
				+ _("Crediting {0} instead would leave the original expense in the accounts.").format(
					frappe.bold(self.expense_account)
				),
				title=_("Wrong Expense Account"),
			)

		account = frappe.db.get_value(
			"Account", self.expense_account, ["company", "root_type", "is_group"], as_dict=True
		)
		if not account:
			frappe.throw(_("Account {0} does not exist.").format(self.expense_account))
		if account.is_group:
			frappe.throw(_("{0} is a group account and cannot be posted to.").format(self.expense_account))
		if account.company != self.company:
			frappe.throw(
				_("Account {0} belongs to {1}.").format(
					frappe.bold(self.expense_account), frappe.bold(account.company)
				),
				title=_("Cross Company"),
			)
		if account.root_type != "Expense":
			frappe.throw(
				_(
					"{0} is a {1} account. Only a cost sitting in an expense account can be capitalized."
				).format(frappe.bold(self.expense_account), frappe.bold(_(account.root_type))),
				title=_("Not An Expense Account"),
			)

	def validate_amount(self):
		"""No double capitalization, and no capitalizing more than was spent."""
		if flt(self.amount) <= 0:
			frappe.throw(_("Amount To Capitalize must be greater than zero."))

		self.already_capitalized = get_capitalized_amount(
			self.purchase_invoice, self.purchase_invoice_item, exclude=self.name
		)
		self.remaining_amount = flt(self.invoice_amount) - flt(self.already_capitalized)

		if flt(self.amount) > flt(self.remaining_amount) + 0.005:
			frappe.throw(
				_("{0} of row {1} has already been capitalized, leaving {2} of {3}.").format(
					frappe.bold(frappe.format_value(self.already_capitalized, {"fieldtype": "Currency"})),
					self.purchase_invoice_item,
					frappe.bold(frappe.format_value(self.remaining_amount, {"fieldtype": "Currency"})),
					frappe.format_value(self.invoice_amount, {"fieldtype": "Currency"}),
				),
				title=_("Already Capitalized"),
			)

	def validate_dates(self):
		purchase_date = frappe.db.get_value("Asset", self.asset, "purchase_date")
		invoice_date = frappe.db.get_value("Purchase Invoice", self.purchase_invoice, "posting_date")

		if purchase_date and getdate(self.posting_date) < getdate(purchase_date):
			frappe.throw(
				_("Posting Date cannot be before the asset's purchase date ({0}).").format(
					frappe.format_value(purchase_date, {"fieldtype": "Date"})
				)
			)

		if invoice_date and getdate(self.posting_date) < getdate(invoice_date):
			frappe.throw(
				_("Posting Date cannot be before the invoice that carried the cost ({0}).").format(
					frappe.format_value(invoice_date, {"fieldtype": "Date"})
				)
			)

	def set_values(self):
		self.current_asset_value = get_asset_value(self.asset, self.finance_book)
		self.new_asset_value = flt(self.current_asset_value) + flt(self.amount)

	# ------------------------------------------------------------------
	# submit / cancel
	# ------------------------------------------------------------------
	def on_submit(self):
		before = snapshot_asset(self.asset, self.finance_book)

		self.create_value_adjustment()

		after = snapshot_asset(self.asset, self.finance_book)
		self.db_set("status", "Capitalized")

		write_log(self, "Capitalize", before, after)

		frappe.msgprint(
			_("{0} capitalized into {1}. Asset value {2} → {3}.").format(
				frappe.format_value(self.amount, {"fieldtype": "Currency"}),
				frappe.bold(self.asset),
				frappe.format_value(before.get("asset_value"), {"fieldtype": "Currency"}),
				frappe.format_value(after.get("asset_value"), {"fieldtype": "Currency"}),
			),
			alert=True,
			indicator="green",
		)

	def create_value_adjustment(self):
		"""Hand the work to ERPNext's own revaluation document."""
		adjustment = frappe.get_doc(
			{
				"doctype": "Asset Value Adjustment",
				"company": self.company,
				"asset": self.asset,
				"date": self.posting_date,
				"finance_book": self.finance_book,
				"current_asset_value": flt(self.current_asset_value),
				"new_asset_value": flt(self.new_asset_value),
				# Credited by the adjustment -> the original expense is nullified.
				"difference_account": self.expense_account,
				"cost_center": self.cost_center,
			}
		)
		adjustment.flags.ignore_permissions = True
		adjustment.insert()
		adjustment.submit()

		self.db_set("asset_value_adjustment", adjustment.name)
		self.db_set("journal_entry", adjustment.journal_entry)
		self.asset_value_adjustment = adjustment.name
		self.journal_entry = adjustment.journal_entry

	def on_cancel(self):
		self.validate_role()

		before = snapshot_asset(self.asset, self.finance_book)
		self.reverse_value_adjustment()
		after = snapshot_asset(self.asset, self.finance_book)

		self.db_set("status", "Reversed")
		write_log(self, "Reverse", before, after, remarks=_("Capitalization cancelled"))

	def reverse_value_adjustment(self):
		"""Reverse by posting a counter-adjustment, not by cancelling the original.

		Both are legitimate accounting, and the counter-entry is the one auditors
		prefer -- the mistake and its correction both stay on the record instead of
		one of them disappearing.

		It is also the only one that works correctly here. Cancelling an Asset Value
		Adjustment makes ERPNext rebuild the depreciation schedule with
		``value_after_depreciation=None``; on an asset carrying opening accumulated
		depreciation (an existing asset, which is exactly our scenario) that path
		produces an **empty schedule**, zeroes the finance-book value and flips the
		status to "Fully Depreciated". Verified on erpnext 15.119.0 -- see
		``docs/known-limitations.md``.

		The counter-adjustment goes through AVA's *submit* path with an explicit new
		value, which is the path that behaves: the asset returns to its exact
		pre-capitalization value and the schedule is rebuilt at the original amount.
		"""
		if not self.asset_value_adjustment:
			return

		current_value = get_asset_value(self.asset, self.finance_book)

		reversal = frappe.get_doc(
			{
				"doctype": "Asset Value Adjustment",
				"company": self.company,
				"asset": self.asset,
				"date": frappe.utils.nowdate(),
				"finance_book": self.finance_book,
				"current_asset_value": flt(current_value),
				"new_asset_value": flt(current_value) - flt(self.amount),
				# Debited this time: the expense goes back where it started.
				"difference_account": self.expense_account,
				"cost_center": self.cost_center,
			}
		)
		reversal.flags.ignore_permissions = True
		reversal.insert()
		reversal.submit()

		self.db_set("reversal_value_adjustment", reversal.name)
		self.db_set("reversal_journal_entry", reversal.journal_entry)
		self.reversal_value_adjustment = reversal.name
		self.reversal_journal_entry = reversal.journal_entry


# ----------------------------------------------------------------------
# helpers
# ----------------------------------------------------------------------
def get_capitalized_amount(purchase_invoice: str, invoice_item: str, exclude: str | None = None) -> float:
	"""How much of one invoice row has already been capitalized.

	Counts submitted documents only: a draft reserves nothing and a cancelled one
	has given its amount back.
	"""
	filters = {
		"purchase_invoice": purchase_invoice,
		"purchase_invoice_item": invoice_item,
		"docstatus": 1,
	}
	if exclude:
		filters["name"] = ("!=", exclude)

	return flt(frappe.db.get_value("Asset Cost Capitalization", filters, "sum(amount)", order_by=None))


def get_asset_value(asset: str, finance_book: str | None = None) -> float:
	"""Written-down value, via ERPNext's own helper."""
	from erpnext.assets.doctype.asset.asset import get_asset_value_after_depreciation

	return flt(get_asset_value_after_depreciation(asset, finance_book))


def snapshot_asset(asset: str, finance_book: str | None = None) -> dict:
	"""Everything the audit log needs to prove what changed.

	Includes the *unbooked* part of the depreciation schedule, because that is what
	a capitalization is supposed to alter -- and what a reviewer will want to check
	was altered correctly.
	"""
	doc = frappe.get_doc("Asset", asset)

	schedules = frappe.get_all(
		"Asset Depreciation Schedule",
		filters={"asset": asset, "docstatus": 1},
		fields=["name", "finance_book", "status"],
	)

	rows = []
	for schedule in schedules:
		if finance_book and schedule.finance_book and schedule.finance_book != finance_book:
			continue
		rows.extend(
			frappe.get_all(
				"Depreciation Schedule",
				filters={"parent": schedule.name},
				fields=[
					"schedule_date",
					"depreciation_amount",
					"accumulated_depreciation_amount",
					"journal_entry",
				],
				order_by="schedule_date asc",
			)
		)

	return {
		"asset_value": get_asset_value(asset, finance_book),
		"gross_purchase_amount": flt(doc.gross_purchase_amount),
		"value_after_depreciation": flt(doc.value_after_depreciation),
		"status": doc.status,
		"schedule": [
			{
				"date": str(row.schedule_date),
				"amount": flt(row.depreciation_amount),
				"accumulated": flt(row.accumulated_depreciation_amount),
				"booked": bool(row.journal_entry),
			}
			for row in rows
		],
	}
