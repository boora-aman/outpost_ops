# Copyright (c) 2026, Aman Boora and contributors
# For license information, please see license.txt
"""Shared fixture helpers for the test suite."""

import frappe
from frappe.utils import flt, nowdate

from outpost_ops.setup.demo_data import FINISHED_GOOD, RAW_MATERIALS, setup_items

TEST_COMPANY = "Sunrise Foods"
TEST_COMPANY_ABBR = "SF"
OTHER_COMPANY = "Moonlight Beverages"
OTHER_COMPANY_ABBR = "MB"


def ensure_fixtures(company: str = TEST_COMPANY, abbr: str = TEST_COMPANY_ABBR) -> str:
	"""Company, items, stock and a BOM. Returns the BOM name.

	Reuses whatever the demo setup already created, so a developer running the
	suite on a seeded site pays almost nothing here.
	"""
	from outpost_ops.setup.demo_data import COMPANIES, create_bom, receive_raw_material, setup_companies

	if not frappe.db.exists("Company", company):
		setup_companies()

	if not frappe.db.exists("Item", FINISHED_GOOD["item_code"]):
		setup_items()

	warehouse = f"Stores - {abbr}"
	if not frappe.db.exists("Bin", {"item_code": RAW_MATERIALS[0]["item_code"], "warehouse": warehouse}):
		receive_raw_material(company, abbr)

	assert COMPANIES  # imported for its side-effect-free constants only
	return create_bom(company)


# Enough raw material for this many finished units, kept topped up.
STOCK_TARGET_UNITS = 20_000


def ensure_test_stock(company: str = TEST_COMPANY, abbr: str = TEST_COMPANY_ABBR):
	"""Class-level fixture: guarantee the raw material the tests will consume.

	**Call from setUpClass, never from inside a test.** It commits, and a commit in
	the middle of a test would make that test's own half-built data permanent --
	which is exactly how a leaked Batch Number Counter row once broke an unrelated
	assertion in the concurrency suite.
	"""
	ensure_fixtures(company, abbr)
	top_up_raw_material(company, abbr)


def top_up_raw_material(company: str, abbr: str, target_units: int = STOCK_TARGET_UNITS):
	"""Receive raw material up to the target level.

	Necessary because ERPNext commits while posting the stock ledger, so stock
	consumed by a test is *not* rolled back with it. Without a top-up the suite
	slowly drains its own fixtures and starts failing on "insufficient material"
	after enough runs -- a false failure that says nothing about the code.
	"""
	warehouse = f"Stores - {abbr}"
	shortfall = []

	for raw in RAW_MATERIALS:
		needed = raw["qty_per_unit"] * target_units
		available = flt(
			frappe.db.get_value("Bin", {"item_code": raw["item_code"], "warehouse": warehouse}, "actual_qty")
		)
		if available < needed:
			shortfall.append((raw, needed - available))

	if not shortfall:
		return

	entry = frappe.get_doc(
		{
			"doctype": "Stock Entry",
			"stock_entry_type": "Material Receipt",
			"purpose": "Material Receipt",
			"company": company,
			"remarks": "outpost_ops test stock top-up",
			"items": [
				{
					"item_code": raw["item_code"],
					"qty": qty,
					"t_warehouse": warehouse,
					"basic_rate": raw["rate"],
					"uom": raw["stock_uom"],
					"stock_uom": raw["stock_uom"],
					"conversion_factor": 1,
				}
				for raw, qty in shortfall
			],
		}
	)
	entry.insert()
	entry.submit()
	frappe.db.commit()


def ensure_default_numbering_rule():
	"""The catch-all numbering rule, in case the site was never installed with it."""
	from outpost_ops.install import create_default_numbering_rule

	create_default_numbering_rule()


def make_work_order(
	qty: float = 1000,
	company: str = TEST_COMPANY,
	abbr: str = TEST_COMPANY_ABBR,
	submit: bool = True,
) -> str:
	"""A fresh submitted Work Order, so tests never contend over shared data."""
	bom = ensure_fixtures(company, abbr)

	wo = frappe.get_doc(
		{
			"doctype": "Work Order",
			"production_item": FINISHED_GOOD["item_code"],
			"bom_no": bom,
			"qty": qty,
			"company": company,
			"source_warehouse": f"Stores - {abbr}",
			"wip_warehouse": f"Work In Progress - {abbr}",
			"fg_warehouse": f"Finished Goods - {abbr}",
			"transfer_material_against": "Work Order",
			"skip_transfer": 1,
			"planned_start_date": nowdate() + " 09:00:00",
		}
	)
	wo.insert()
	if submit:
		wo.submit()
	return wo.name


def make_assignment(work_order: str, qty: float, submit: bool = True, **kwargs):
	doc = frappe.get_doc(
		{
			"doctype": "Production Batch Assignment",
			"work_order": work_order,
			"qty": qty,
			"manufacturing_date": kwargs.pop("manufacturing_date", nowdate()),
			**kwargs,
		}
	)
	doc.insert()
	if submit:
		doc.submit()
	return doc


def cleanup_work_order(work_order: str):
	"""Remove a Work Order and everything this app hung off it.

	Needed because the concurrency tests commit for real -- rollback cannot clean
	up after threads that ran in their own transactions.
	"""
	assignments = frappe.get_all(
		"Production Batch Assignment",
		filters={"work_order": work_order},
		fields=["name", "docstatus", "batch"],
	)
	for row in assignments:
		if row.docstatus == 1:
			doc = frappe.get_doc("Production Batch Assignment", row.name)
			doc.flags.ignore_permissions = True
			try:
				doc.cancel()
			except Exception:
				pass
		frappe.delete_doc("Production Batch Assignment", row.name, force=True, ignore_permissions=True)
		if row.batch and frappe.db.exists("Batch", row.batch):
			frappe.delete_doc("Batch", row.batch, force=True, ignore_permissions=True)

	if frappe.db.exists("Work Order", work_order):
		wo = frappe.get_doc("Work Order", work_order)
		if wo.docstatus == 1:
			try:
				wo.cancel()
			except Exception:
				pass
		frappe.delete_doc("Work Order", work_order, force=True, ignore_permissions=True)

	frappe.db.commit()
