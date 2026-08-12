# Copyright (c) 2026, Aman Boora and contributors
# For license information, please see license.txt
"""Multi-company isolation on the asset side.

> "Asset Capitalization must respect company boundaries -- no cross-company leakage
> of assets, invoices, or audit entries."

Tested with a second Asset Manager who is restricted to the other company, so the
question asked is the real one: holding the right *role* must not be enough if the
*company* is wrong.
"""

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import flt

from outpost_ops.asset_ops.api import capitalize, get_audit_trail, get_capitalizable_invoice_rows
from outpost_ops.setup.asset_demo import (
	ASSET_MANAGER,
	FREIGHT_VALUE,
	PASSWORD,
	make_asset,
	make_freight_invoice,
	setup_asset_demo,
)
from outpost_ops.tests.utils import OTHER_COMPANY, TEST_COMPANY

OTHER_ASSET_MANAGER = "asset.manager@moonlight.test"


class TestAssetCompanyIsolation(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		setup_asset_demo()
		ensure_other_company_asset_manager()
		frappe.db.commit()

	def setUp(self):
		frappe.set_user("Administrator")
		self.asset = make_asset(company=TEST_COMPANY)
		self.invoice = make_freight_invoice(company=TEST_COMPANY)
		frappe.db.commit()

		frappe.set_user(ASSET_MANAGER)
		self.row = get_capitalizable_invoice_rows(self.invoice)[0]

	def tearDown(self):
		frappe.set_user("Administrator")

	# ------------------------------------------------------------------
	def test_capitalization_is_invisible_to_the_other_company(self):
		result = capitalize(
			asset=self.asset,
			purchase_invoice=self.invoice,
			purchase_invoice_item=self.row["name"],
			amount=FREIGHT_VALUE,
		)

		frappe.set_user(OTHER_ASSET_MANAGER)
		visible = frappe.get_list(
			"Asset Cost Capitalization",
			filters={"name": result["name"]},
			fields=["name"],
			ignore_permissions=False,
		)
		self.assertEqual(visible, [], "a Sunrise capitalization was listed for a Moonlight user")

	def test_audit_entries_are_invisible_to_the_other_company(self):
		"""The log must not leak what the documents hide."""
		result = capitalize(
			asset=self.asset,
			purchase_invoice=self.invoice,
			purchase_invoice_item=self.row["name"],
			amount=FREIGHT_VALUE,
		)
		self.assertEqual(len(get_audit_trail(capitalization=result["name"])), 1)

		frappe.set_user(OTHER_ASSET_MANAGER)
		self.assertEqual(get_audit_trail(capitalization=result["name"]), [])

	def test_other_company_cannot_capitalize_into_this_asset(self):
		"""Right role, wrong company: refused."""
		frappe.set_user(OTHER_ASSET_MANAGER)

		with self.assertRaises((frappe.PermissionError, frappe.ValidationError)):
			capitalize(
				asset=self.asset,
				purchase_invoice=self.invoice,
				purchase_invoice_item=self.row["name"],
				amount=FREIGHT_VALUE,
			)

	def test_an_invoice_from_another_company_cannot_fund_this_asset(self):
		"""Cross-company mixing inside one document, refused by validation.

		A Moonlight invoice paying for a Sunrise asset would move cost between two
		sets of books.
		"""
		other_invoice = make_freight_invoice(company=OTHER_COMPANY)
		frappe.db.commit()

		frappe.set_user(ASSET_MANAGER)
		row = frappe.db.get_value("Purchase Invoice Item", {"parent": other_invoice}, "name")

		with self.assertRaises(frappe.ValidationError) as caught:
			capitalize(
				asset=self.asset,
				purchase_invoice=other_invoice,
				purchase_invoice_item=row,
				amount=FREIGHT_VALUE,
			)

		message = frappe.utils.strip_html(str(caught.exception))
		self.assertTrue(
			OTHER_COMPANY in message or "belongs to" in message,
			f"unexpected message: {message}",
		)

	def test_own_company_still_works(self):
		"""The isolation rule must not block the legitimate case."""
		result = capitalize(
			asset=self.asset,
			purchase_invoice=self.invoice,
			purchase_invoice_item=self.row["name"],
			amount=FREIGHT_VALUE,
		)
		self.assertEqual(result["status"], "Capitalized")
		self.assertEqual(flt(result["amount"]), FREIGHT_VALUE)


def ensure_other_company_asset_manager():
	"""An Asset Manager restricted to Moonlight Beverages."""
	if not frappe.db.exists("User", OTHER_ASSET_MANAGER):
		frappe.get_doc(
			{
				"doctype": "User",
				"email": OTHER_ASSET_MANAGER,
				"first_name": "Meera",
				"last_name": "AssetManager",
				"send_welcome_email": 0,
				"new_password": PASSWORD,
				"roles": [{"role": "Asset Manager"}, {"role": "Accounts User"}],
			}
		).insert(ignore_permissions=True)

	if not frappe.db.exists(
		"User Permission",
		{"user": OTHER_ASSET_MANAGER, "allow": "Company", "for_value": OTHER_COMPANY},
	):
		frappe.get_doc(
			{
				"doctype": "User Permission",
				"user": OTHER_ASSET_MANAGER,
				"allow": "Company",
				"for_value": OTHER_COMPANY,
				"apply_to_all_doctypes": 1,
			}
		).insert(ignore_permissions=True)
