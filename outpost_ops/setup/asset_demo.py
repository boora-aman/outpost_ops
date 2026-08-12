# Copyright (c) 2026, Aman Boora and contributors
# For license information, please see license.txt
"""Sample data for the asset-capitalization scenario, exactly as specified.

    Asset value            = 1,000,000
    Later freight invoice  =    40,000, booked to a freight *expense* account

Run with::

    bench --site <site> execute outpost_ops.setup.asset_demo.setup_asset_demo

Idempotent: re-running it reuses whatever already exists.
"""

import frappe
from frappe.utils import add_months, add_years, flt, getdate, nowdate

from outpost_ops.setup.demo_data import COMPANIES

ASSET_ITEM = "AST-BOTTLING-MACHINE"
FREIGHT_ITEM = "SRV-FREIGHT"
ASSET_CATEGORY = "Outpost Plant and Machinery"
SUPPLIER = "Outpost Machinery Supplier"
ASSET_VALUE = 1_000_000
FREIGHT_VALUE = 40_000
USEFUL_LIFE_YEARS = 10
BOOKED_YEARS = 2

ASSET_MANAGER = "asset.manager@outpost.test"
ACCOUNTS_USER = "accounts.user@outpost.test"
PASSWORD = "OutpostOps@2026"


def setup_asset_demo(company: str = "Sunrise Foods", abbr: str = "SF"):
	ensure_fiscal_years()
	ensure_users()
	ensure_supplier()
	category = ensure_asset_category(company, abbr)
	ensure_items(category)
	location = ensure_location(company)

	asset = ensure_asset(company, location)
	invoice = ensure_freight_invoice(company, abbr)

	frappe.db.commit()
	print_summary(asset, invoice)
	return {"asset": asset, "purchase_invoice": invoice}


# ---------------------------------------------------------------------------
def ensure_fiscal_years(back: int = 4, forward: int = 12):
	"""Fiscal years around today.

	A backdated asset and a ten-year depreciation schedule both need fiscal years
	that a freshly created site does not have -- ERPNext raises FiscalYearError while
	building the schedule. The window is derived from the existing fiscal year, so
	this works for any country's start month, not just April.
	"""
	base = frappe.get_all(
		"Fiscal Year",
		fields=["name", "year_start_date", "year_end_date"],
		order_by="year_start_date asc",
		limit=1,
	)
	if not base:
		return

	start = getdate(base[0].year_start_date)
	end = getdate(base[0].year_end_date)

	for offset in range(-back, forward + 1):
		if offset == 0:
			continue

		year_start = add_years(start, offset)
		year_end = add_years(end, offset)
		name = f"{year_start.year}-{year_end.year}"

		if frappe.db.exists("Fiscal Year", name):
			continue

		frappe.get_doc(
			{
				"doctype": "Fiscal Year",
				"year": name,
				"year_start_date": year_start,
				"year_end_date": year_end,
				"disabled": 0,
			}
		).insert(ignore_permissions=True)

	frappe.db.commit()


def ensure_users():
	"""Two users: one with the Asset Manager role, one deliberately without it.

	The second one is what makes the security test meaningful -- somebody who can
	log in, read accounting data, and still must not be able to capitalize.
	"""
	from outpost_ops.setup.roles import ensure_roles

	ensure_roles()

	users = [
		(ASSET_MANAGER, "Asha", "AssetManager", ["Asset Manager", "Accounts User"]),
		(ACCOUNTS_USER, "Vikram", "Accountant", ["Accounts User"]),
	]

	for email, first_name, last_name, roles in users:
		if not frappe.db.exists("User", email):
			print(f"Creating user {email} ...")
			frappe.get_doc(
				{
					"doctype": "User",
					"email": email,
					"first_name": first_name,
					"last_name": last_name,
					"send_welcome_email": 0,
					"new_password": PASSWORD,
					"roles": [{"role": role} for role in roles],
				}
			).insert(ignore_permissions=True)
			continue

		# Keep roles in step on re-runs.
		user = frappe.get_doc("User", email)
		existing = {row.role for row in user.roles}
		missing = [role for role in roles if role not in existing]
		if missing:
			for role in missing:
				user.append("roles", {"role": role})
			user.save(ignore_permissions=True)


def ensure_supplier():
	if frappe.db.exists("Supplier", SUPPLIER):
		return
	frappe.get_doc(
		{
			"doctype": "Supplier",
			"supplier_name": SUPPLIER,
			"supplier_group": frappe.db.get_value("Supplier Group", {"is_group": 0}, "name")
			or "All Supplier Groups",
		}
	).insert(ignore_permissions=True)


def ensure_asset_category(company: str, abbr: str) -> str:
	"""Asset Category with the three accounts depreciation needs."""
	if frappe.db.exists("Asset Category", ASSET_CATEGORY):
		return ASSET_CATEGORY

	print(f"Creating asset category {ASSET_CATEGORY} ...")
	fixed_asset_account = find_fixed_asset_account(company)
	accumulated = find_account(company, "Accumulated Depreciation", root_type="Asset")
	expense = find_account(company, "Depreciation", root_type="Expense")

	if not (fixed_asset_account and accumulated and expense):
		frappe.throw(
			"Could not find the depreciation accounts in the chart of accounts for "
			f"{company}: fixed_asset={fixed_asset_account}, accumulated={accumulated}, expense={expense}"
		)

	doc = frappe.get_doc(
		{
			"doctype": "Asset Category",
			"asset_category_name": ASSET_CATEGORY,
			"enable_cwip_accounting": 0,
			"accounts": [
				{
					"company_name": c["company_name"],
					"fixed_asset_account": find_fixed_asset_account(c["company_name"]),
					"accumulated_depreciation_account": find_account(
						c["company_name"], "Accumulated Depreciation", "Asset"
					),
					"depreciation_expense_account": find_account(
						c["company_name"], "Depreciation", "Expense"
					),
				}
				for c in COMPANIES
				if frappe.db.exists("Company", c["company_name"])
			],
		}
	)
	doc.insert(ignore_permissions=True)
	return doc.name


def find_fixed_asset_account(company: str) -> str | None:
	"""The account a machine's cost sits in.

	Chart-of-accounts naming varies by template and country -- India's "Standard
	with Numbers" calls it "Plants and Machineries", not "Plant and Machinery" --
	so try the likely names and then fall back to any leaf under the Fixed Assets
	group rather than hardcoding one string.
	"""
	for pattern in ("Plants and Machineries", "Plant", "Capital Equipment", "Machin"):
		account = find_account(company, pattern, root_type="Asset")
		if account:
			return account

	return frappe.db.get_value(
		"Account",
		{
			"company": company,
			"is_group": 0,
			"root_type": "Asset",
			"parent_account": ("like", "%Fixed Asset%"),
			"account_name": ("not like", "%Accumulated%"),
		},
		"name",
	)


def find_account(company: str, name_like: str, root_type: str | None = None) -> str | None:
	filters = {"company": company, "is_group": 0, "account_name": ("like", f"%{name_like}%")}
	if root_type:
		filters["root_type"] = root_type
	return frappe.db.get_value("Account", filters, "name")


def ensure_items(category: str):
	if not frappe.db.exists("Item", ASSET_ITEM):
		print(f"Creating asset item {ASSET_ITEM} ...")
		frappe.get_doc(
			{
				"doctype": "Item",
				"item_code": ASSET_ITEM,
				"item_name": "Bottling Machine",
				"item_group": frappe.db.get_value("Item Group", {"is_group": 0}, "name"),
				"stock_uom": "Nos",
				"is_stock_item": 0,
				"is_fixed_asset": 1,
				"asset_category": category,
				"auto_create_assets": 0,
			}
		).insert(ignore_permissions=True)

	if not frappe.db.exists("Item", FREIGHT_ITEM):
		print(f"Creating service item {FREIGHT_ITEM} ...")
		frappe.get_doc(
			{
				"doctype": "Item",
				"item_code": FREIGHT_ITEM,
				"item_name": "Inward Freight",
				"item_group": frappe.db.get_value("Item Group", {"is_group": 0}, "name"),
				"stock_uom": "Nos",
				"is_stock_item": 0,
			}
		).insert(ignore_permissions=True)


def ensure_location(company: str) -> str:
	name = f"Plant - {company}"
	if not frappe.db.exists("Location", name):
		frappe.get_doc({"doctype": "Location", "location_name": name}).insert(ignore_permissions=True)
	return name


def ensure_asset(company: str, location: str) -> str:
	"""The demo asset: created once, then reused.

	Backdated deliberately: the interesting part of a capitalization is what it does
	to the *remaining* schedule, which only exists if some depreciation has already
	been booked.
	"""
	existing = frappe.db.get_value(
		"Asset", {"item_code": ASSET_ITEM, "company": company, "docstatus": 1}, "name"
	)
	if existing:
		print(f"Asset already exists: {existing}")
		return existing

	return make_asset(company, location)


def make_asset(
	company: str = "Sunrise Foods",
	location: str | None = None,
	value: float = ASSET_VALUE,
	booked_years: int = BOOKED_YEARS,
	useful_life: int = USEFUL_LIFE_YEARS,
) -> str:
	"""Create a *new* depreciating asset in the scenario's shape.

	Separate from ``ensure_asset`` because the tests need a fresh asset each time:
	ERPNext commits while posting journal entries and depreciation schedules, so a
	capitalization is **not** undone by the test runner's rollback, and tests sharing
	one asset would contaminate each other.
	"""
	ensure_fiscal_years()
	location = location or ensure_location(company)
	purchase_date = add_years(nowdate(), -booked_years)

	asset = frappe.get_doc(
		{
			"doctype": "Asset",
			"asset_name": f"Bottling Machine {frappe.generate_hash(length=6)}",
			"item_code": ASSET_ITEM,
			"asset_category": ASSET_CATEGORY,
			"company": company,
			"location": location,
			"is_existing_asset": 1,
			"purchase_date": purchase_date,
			"available_for_use_date": purchase_date,
			"gross_purchase_amount": value,
			"asset_quantity": 1,
			"calculate_depreciation": 1,
			# Two annual charges already booked, so the written-down value is
			# 800,000 and there are eight periods left for a capitalization to
			# change. Without this the "revise the remaining schedule" behaviour
			# would have nothing interesting to revise.
			"opening_accumulated_depreciation": value / useful_life * booked_years,
			"opening_number_of_booked_depreciations": booked_years,
			"finance_books": [
				{
					"depreciation_method": "Straight Line",
					"total_number_of_depreciations": useful_life,
					"frequency_of_depreciation": 12,
					"depreciation_start_date": add_months(purchase_date, 12 * (booked_years + 1)),
					"expected_value_after_useful_life": 0,
				}
			],
		}
	)
	asset.insert(ignore_permissions=True)
	asset.submit()
	return asset.name


def ensure_freight_invoice(company: str, abbr: str) -> str:
	"""The demo freight bill: created once, then reused."""
	existing = frappe.db.get_value(
		"Purchase Invoice",
		{"company": company, "docstatus": 1, "remarks": ("like", "%outpost_ops freight demo%")},
		"name",
	)
	if existing:
		print(f"Freight invoice already exists: {existing}")
		return existing

	return make_freight_invoice(company)


def make_freight_invoice(company: str = "Sunrise Foods", amount: float = FREIGHT_VALUE) -> str:
	"""A *new* freight bill booked to an expense account -- the mistake to fix.

	One per test, for the same reason as ``make_asset``: a capitalized invoice row is
	consumed permanently, so tests cannot share one.
	"""
	ensure_supplier()
	ensure_items(ASSET_CATEGORY)

	expense_account = (
		find_account(company, "Freight and Forwarding", "Expense")
		or find_account(company, "Freight", "Expense")
		or find_account(company, "Miscellaneous Expenses", "Expense")
	)
	if not expense_account:
		frappe.throw(f"No freight/misc expense account found for {company}")

	print(f"Creating freight invoice for {amount} against {expense_account} ...")
	invoice = frappe.get_doc(
		{
			"doctype": "Purchase Invoice",
			"company": company,
			"supplier": SUPPLIER,
			"posting_date": nowdate(),
			"due_date": nowdate(),
			"remarks": "outpost_ops freight demo: transportation of the bottling machine",
			"items": [
				{
					"item_code": FREIGHT_ITEM,
					"qty": 1,
					"rate": amount,
					"expense_account": expense_account,
					"cost_center": frappe.db.get_value("Company", company, "cost_center"),
					"description": "Transportation of bottling machine from port",
				}
			],
		}
	)
	invoice.insert(ignore_permissions=True)
	invoice.submit()
	return invoice.name


def print_summary(asset: str, invoice: str):
	from outpost_ops.asset_ops.doctype.asset_cost_capitalization.asset_cost_capitalization import (
		get_asset_value,
	)

	row = frappe.db.get_value(
		"Purchase Invoice Item", {"parent": invoice}, ["name", "amount", "expense_account"], as_dict=True
	)

	print("\nAsset capitalization scenario ready.")
	print(f"  Asset            : {asset}")
	print(f"  Gross value      : {flt(frappe.db.get_value('Asset', asset, 'gross_purchase_amount')):,.2f}")
	print(f"  Written-down now : {get_asset_value(asset):,.2f}")
	print(f"  Freight invoice  : {invoice}  row {row.name}")
	print(f"  Freight amount   : {flt(row.amount):,.2f} booked to {row.expense_account}")
	print(f"  Asset Manager    : {ASSET_MANAGER} / {PASSWORD}")
	print(f"  Plain accountant : {ACCOUNTS_USER} / {PASSWORD}  (must be refused)")
