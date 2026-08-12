# Copyright (c) 2026, Aman Boora and contributors
# For license information, please see license.txt
"""Asset cost capitalization.

The scenario under test is the one specified: an asset bought for 1,000,000, two
years depreciated (written down to 800,000), and a 40,000 freight invoice already
booked to a freight *expense* account.

The security tests go through the whitelisted API as a real signed-in user without
the role -- the same route a ``curl`` would take -- because that is what the
requirement asks to be blocked, not a hidden button.
"""

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import flt

from outpost_ops.asset_ops.api import (
	capitalize,
	get_audit_trail,
	get_capitalizable_invoice_rows,
	preview_impact,
	reverse,
)
from outpost_ops.asset_ops.doctype.asset_cost_capitalization.asset_cost_capitalization import (
	get_asset_value,
)
from outpost_ops.setup.asset_demo import (
	ACCOUNTS_USER,
	ASSET_MANAGER,
	FREIGHT_VALUE,
	make_asset,
	make_freight_invoice,
	setup_asset_demo,
)

WRITTEN_DOWN_VALUE = 800_000
REMAINING_YEARS = 8


class TestAssetCapitalization(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		# Masters, users, fiscal years and the reviewer-facing demo records.
		setup_asset_demo()
		frappe.db.commit()

	def setUp(self):
		"""A fresh asset and a fresh freight invoice for every test.

		Necessary, not fastidious: ERPNext commits while posting journal entries and
		rebuilding depreciation schedules, so a capitalization survives the test
		runner's rollback. Tests sharing one asset would see each other's postings --
		which is exactly how this suite first failed.
		"""
		frappe.set_user("Administrator")
		self.asset = make_asset()
		self.invoice = make_freight_invoice()
		frappe.db.commit()

		frappe.set_user(ASSET_MANAGER)
		self.row = get_capitalizable_invoice_rows(self.invoice)[0]

	def tearDown(self):
		frappe.set_user("Administrator")

	def do_capitalize(self, amount=FREIGHT_VALUE, **kwargs):
		return capitalize(
			asset=self.asset,
			purchase_invoice=self.invoice,
			purchase_invoice_item=self.row["name"],
			amount=amount,
			**kwargs,
		)

	# ------------------------------------------------------------------
	# the scenario
	# ------------------------------------------------------------------
	def test_starting_position_matches_the_scenario(self):
		self.assertEqual(flt(frappe.db.get_value("Asset", self.asset, "gross_purchase_amount")), 1_000_000)
		self.assertEqual(flt(get_asset_value(self.asset)), WRITTEN_DOWN_VALUE)
		self.assertEqual(flt(self.row["amount"]), FREIGHT_VALUE)
		self.assertEqual(frappe.db.get_value("Account", self.row["expense_account"], "root_type"), "Expense")

	def test_preview_shows_the_accounting_impact_without_posting(self):
		"""800,000 over 8 years is 100,000; adding 40,000 makes it 105,000."""
		before = get_asset_value(self.asset)

		impact = preview_impact(self.asset, FREIGHT_VALUE)

		self.assertEqual(flt(impact["current_asset_value"]), WRITTEN_DOWN_VALUE)
		self.assertEqual(flt(impact["new_asset_value"]), WRITTEN_DOWN_VALUE + FREIGHT_VALUE)
		self.assertEqual(impact["remaining_periods"], REMAINING_YEARS)
		self.assertEqual(flt(impact["depreciation_per_period_now"]), 100_000)
		self.assertEqual(flt(impact["depreciation_per_period_after"]), 105_000)

		# Nothing was posted.
		self.assertEqual(flt(get_asset_value(self.asset)), before)

	def test_capitalization_raises_asset_value_and_nullifies_the_expense(self):
		result = self.do_capitalize()

		self.assertEqual(result["status"], "Capitalized")
		self.assertEqual(flt(result["asset_value_before"]), WRITTEN_DOWN_VALUE)
		self.assertEqual(flt(result["asset_value_after"]), WRITTEN_DOWN_VALUE + FREIGHT_VALUE)
		self.assertEqual(flt(get_asset_value(self.asset)), WRITTEN_DOWN_VALUE + FREIGHT_VALUE)

		journal = frappe.get_doc("Journal Entry", result["journal_entry"])
		self.assertEqual(journal.docstatus, 1)

		debits = {row.account: flt(row.debit) for row in journal.accounts if row.debit}
		credits = {row.account: flt(row.credit) for row in journal.accounts if row.credit}

		# The asset account is debited...
		fixed_asset_account = get_fixed_asset_account(self.asset)
		self.assertEqual(debits.get(fixed_asset_account), FREIGHT_VALUE)
		# ...and the original expense account is credited, which is what removes the
		# expense from the P&L.
		self.assertEqual(credits.get(self.row["expense_account"]), FREIGHT_VALUE)
		self.assertEqual(sum(debits.values()), sum(credits.values()))

	def test_future_depreciation_is_revised_and_booked_periods_are_not(self):
		before = get_active_schedule(self.asset)
		self.assertEqual(len(before), REMAINING_YEARS)
		self.assertTrue(all(flt(row.depreciation_amount) == 100_000 for row in before))

		self.do_capitalize()

		after = get_active_schedule(self.asset)
		self.assertEqual(len(after), REMAINING_YEARS, "the number of remaining periods must not change")
		self.assertTrue(
			all(flt(row.depreciation_amount) == 105_000 for row in after),
			f"expected 105,000 per period, got {[flt(r.depreciation_amount) for r in after]}",
		)
		# Nothing already booked was touched.
		self.assertTrue(all(not row.journal_entry for row in after))
		self.assertEqual(
			flt(frappe.db.get_value("Asset", self.asset, "opening_accumulated_depreciation")), 200_000
		)

	# ------------------------------------------------------------------
	# double capitalization
	# ------------------------------------------------------------------
	def test_the_same_cost_cannot_be_capitalized_twice(self):
		self.do_capitalize()

		with self.assertRaises(frappe.ValidationError) as caught:
			self.do_capitalize()

		self.assertIn("already been capitalized", frappe.utils.strip_html(str(caught.exception)))

	def test_partial_capitalization_tracks_the_remainder(self):
		"""Half now, half later -- and never more than the invoice row."""
		self.do_capitalize(amount=25_000)

		rows = get_capitalizable_invoice_rows(self.invoice)
		row = next(r for r in rows if r["name"] == self.row["name"])
		self.assertEqual(flt(row["already_capitalized"]), 25_000)
		self.assertEqual(flt(row["remaining_amount"]), 15_000)

		self.do_capitalize(amount=15_000)

		with self.assertRaises(frappe.ValidationError):
			self.do_capitalize(amount=1)

		self.assertEqual(flt(get_asset_value(self.asset)), WRITTEN_DOWN_VALUE + FREIGHT_VALUE)

	def test_capitalizing_more_than_the_invoice_row_is_refused(self):
		with self.assertRaises(frappe.ValidationError):
			self.do_capitalize(amount=FREIGHT_VALUE + 1)

	def test_crediting_a_different_account_is_refused(self):
		"""Crediting elsewhere would leave the original expense in the accounts."""
		other = frappe.db.get_value(
			"Account",
			{
				"company": frappe.db.get_value("Asset", self.asset, "company"),
				"root_type": "Expense",
				"is_group": 0,
				"name": ("!=", self.row["expense_account"]),
			},
			"name",
		)

		with self.assertRaises(frappe.ValidationError) as caught:
			self.do_capitalize(expense_account=other)

		self.assertIn("must be credited back", frappe.utils.strip_html(str(caught.exception)))

	# ------------------------------------------------------------------
	# reversal
	# ------------------------------------------------------------------
	def test_reversal_restores_the_asset_and_the_schedule(self):
		result = self.do_capitalize()

		reverse(result["name"], reason="wrong invoice row")

		self.assertEqual(flt(get_asset_value(self.asset)), WRITTEN_DOWN_VALUE)
		self.assertEqual(
			frappe.db.get_value("Asset Cost Capitalization", result["name"], "status"), "Reversed"
		)

		schedule = get_active_schedule(self.asset)
		self.assertEqual(len(schedule), REMAINING_YEARS)
		self.assertTrue(all(flt(row.depreciation_amount) == 100_000 for row in schedule))

		# The asset must not be left looking finished.
		self.assertEqual(frappe.db.get_value("Asset", self.asset, "status"), "Partially Depreciated")

	def test_reversal_posts_a_mirror_image_journal_entry(self):
		result = self.do_capitalize()
		reverse(result["name"])

		doc = frappe.get_doc("Asset Cost Capitalization", result["name"])
		self.assertTrue(doc.reversal_journal_entry, "no reversing journal entry was posted")

		original = frappe.get_doc("Journal Entry", doc.journal_entry)
		reversal = frappe.get_doc("Journal Entry", doc.reversal_journal_entry)

		original_debits = {row.account: flt(row.debit) for row in original.accounts if row.debit}
		reversal_credits = {row.account: flt(row.credit) for row in reversal.accounts if row.credit}
		self.assertEqual(original_debits, reversal_credits, "the reversal must mirror the original")

		# Both entries remain on the record -- the mistake and its correction.
		self.assertEqual(original.docstatus, 1)
		self.assertEqual(reversal.docstatus, 1)

	def test_reversal_frees_the_invoice_row_again(self):
		result = self.do_capitalize()
		reverse(result["name"])

		rows = get_capitalizable_invoice_rows(self.invoice)
		row = next(r for r in rows if r["name"] == self.row["name"])
		self.assertEqual(flt(row["already_capitalized"]), 0)
		self.assertEqual(flt(row["remaining_amount"]), FREIGHT_VALUE)

	# ------------------------------------------------------------------
	# security
	# ------------------------------------------------------------------
	def test_a_user_without_the_role_is_refused_by_the_api(self):
		"""The decisive test: a direct API call, not a hidden button."""
		frappe.set_user(ACCOUNTS_USER)

		with self.assertRaises(frappe.PermissionError) as caught:
			capitalize(
				asset=self.asset,
				purchase_invoice=self.invoice,
				purchase_invoice_item=self.row["name"],
				amount=FREIGHT_VALUE,
			)

		message = frappe.utils.strip_html(str(caught.exception))
		self.assertIn("Asset Manager", message, "the refusal must say what is required")
		self.assertIn(ACCOUNTS_USER, message)

	def test_a_user_without_the_role_cannot_build_the_document_either(self):
		"""Bypassing the API and saving the DocType directly must fail too."""
		frappe.set_user(ACCOUNTS_USER)

		doc = frappe.get_doc(
			{
				"doctype": "Asset Cost Capitalization",
				"asset": self.asset,
				"purchase_invoice": self.invoice,
				"purchase_invoice_item": self.row["name"],
				"amount": FREIGHT_VALUE,
				"posting_date": frappe.utils.nowdate(),
			}
		)
		self.assertRaises(frappe.PermissionError, doc.insert)

	def test_a_user_without_the_role_cannot_reverse(self):
		result = self.do_capitalize()
		frappe.set_user(ACCOUNTS_USER)

		self.assertRaises(frappe.PermissionError, reverse, result["name"])

	def test_a_user_without_the_role_cannot_preview(self):
		frappe.set_user(ACCOUNTS_USER)
		self.assertRaises(frappe.PermissionError, preview_impact, self.asset, FREIGHT_VALUE)

	# ------------------------------------------------------------------
	# audit trail
	# ------------------------------------------------------------------
	def test_every_capitalization_and_reversal_is_logged(self):
		result = self.do_capitalize()

		trail = get_audit_trail(capitalization=result["name"])
		self.assertEqual(len(trail), 1)

		entry = trail[0]
		self.assertEqual(entry["action"], "Capitalize")
		self.assertEqual(entry["performed_by"], ASSET_MANAGER)
		self.assertEqual(flt(entry["amount"]), FREIGHT_VALUE)
		self.assertEqual(flt(entry["asset_value_before"]), WRITTEN_DOWN_VALUE)
		self.assertEqual(flt(entry["asset_value_after"]), WRITTEN_DOWN_VALUE + FREIGHT_VALUE)
		self.assertTrue(entry["performed_at"])
		self.assertEqual(entry["journal_entry"], result["journal_entry"])

		reverse(result["name"], reason="mistake")

		trail = get_audit_trail(capitalization=result["name"])
		self.assertEqual(len(trail), 2)
		self.assertEqual({row["action"] for row in trail}, {"Capitalize", "Reverse"})

	def test_the_log_records_the_depreciation_schedule_on_both_sides(self):
		"""'What changed' has to include the schedule, or the log proves nothing."""
		import json

		result = self.do_capitalize()

		log = frappe.get_doc(
			"Asset Capitalization Audit Log", {"capitalization": result["name"], "action": "Capitalize"}
		)
		details = json.loads(log.details)

		self.assertIn("before", details)
		self.assertIn("after", details)
		self.assertEqual(flt(details["before"]["asset_value"]), WRITTEN_DOWN_VALUE)
		self.assertEqual(flt(details["after"]["asset_value"]), WRITTEN_DOWN_VALUE + FREIGHT_VALUE)

		before_unbooked = [row for row in details["before"]["schedule"] if not row["booked"]]
		after_unbooked = [row for row in details["after"]["schedule"] if not row["booked"]]
		self.assertEqual(flt(before_unbooked[0]["amount"]), 100_000)
		self.assertEqual(flt(after_unbooked[0]["amount"]), 105_000)

	def test_the_audit_log_cannot_be_edited(self):
		"""Not even by the role that created it."""
		result = self.do_capitalize()
		log = frappe.get_doc("Asset Capitalization Audit Log", {"capitalization": result["name"]})

		self.assertFalse(
			frappe.has_permission("Asset Capitalization Audit Log", ptype="write", user=ASSET_MANAGER),
			"the audit log must not be writable",
		)
		self.assertFalse(
			frappe.has_permission("Asset Capitalization Audit Log", ptype="delete", user=ASSET_MANAGER),
			"the audit log must not be deletable",
		)
		self.assertTrue(log.name)


# ----------------------------------------------------------------------
def get_active_schedule(asset: str) -> list:
	schedule = frappe.get_all(
		"Asset Depreciation Schedule",
		filters={"asset": asset, "docstatus": 1, "status": "Active"},
		pluck="name",
	)
	if not schedule:
		return []

	return frappe.get_all(
		"Depreciation Schedule",
		filters={"parent": schedule[0]},
		fields=["schedule_date", "depreciation_amount", "journal_entry"],
		order_by="schedule_date asc",
	)


def get_fixed_asset_account(asset: str) -> str:
	from erpnext.assets.doctype.asset.depreciation import get_depreciation_accounts

	doc = frappe.get_doc("Asset", asset)
	return get_depreciation_accounts(doc.asset_category, doc.company)[0]
