# Copyright (c) 2026, Aman Boora and contributors
# For license information, please see license.txt
"""Idempotent sample data for reviewing this app.

Run with::

    bench --site <site> execute outpost_ops.setup.demo_data.setup_all

Every function can be re-run safely -- existing records are left alone -- so a
half-finished setup can simply be run again.

Two companies are created on purpose: multi-company isolation is a requirement,
and a reviewer should be able to click through the leak scenario by hand instead
of only reading a passing test.
"""

import frappe
from frappe.utils import add_days, nowdate

COMPANIES = [
	{"company_name": "Sunrise Foods", "abbr": "SF"},
	{"company_name": "Moonlight Beverages", "abbr": "MB"},
]

FINISHED_GOOD = {
	"item_code": "FG-JUICE-1L",
	"item_name": "Mango Juice 1L",
	"stock_uom": "Nos",
	"has_batch_no": 1,
	"create_new_batch": 1,
	"has_expiry_date": 1,
	"shelf_life_in_days": 180,
}

RAW_MATERIALS = [
	{"item_code": "RM-PULP", "item_name": "Mango Pulp", "stock_uom": "Kg", "qty_per_unit": 0.3, "rate": 90},
	{"item_code": "RM-SUGAR", "item_name": "Sugar", "stock_uom": "Kg", "qty_per_unit": 0.1, "rate": 45},
	{
		"item_code": "RM-BOTTLE",
		"item_name": "Empty Bottle 1L",
		"stock_uom": "Nos",
		"qty_per_unit": 1,
		"rate": 8,
	},
	{
		"item_code": "RM-LABEL",
		"item_name": "Product Label",
		"stock_uom": "Nos",
		"qty_per_unit": 1,
		"rate": 1.5,
	},
]

USERS = [
	{
		"email": "operator1@sunrise.test",
		"first_name": "Ramesh",
		"last_name": "Operator",
		"roles": ["Manufacturing User", "Stock User"],
		"company": "Sunrise Foods",
	},
	{
		"email": "operator2@sunrise.test",
		"first_name": "Suresh",
		"last_name": "Operator",
		"roles": ["Manufacturing User", "Stock User"],
		"company": "Sunrise Foods",
	},
	{
		"email": "operator@moonlight.test",
		"first_name": "Mohan",
		"last_name": "Operator",
		"roles": ["Manufacturing User", "Stock User"],
		"company": "Moonlight Beverages",
	},
	{
		"email": "prod.manager@sunrise.test",
		"first_name": "Priya",
		"last_name": "Manager",
		# Manager roles are additive in ERPNext: read permission on Work Order and
		# Stock Entry comes from the *User* roles, so a manager needs both.
		"roles": ["Manufacturing Manager", "Manufacturing User", "Stock Manager", "Stock User"],
		"company": "Sunrise Foods",
	},
]


# ---------------------------------------------------------------------------
def setup_all():
	setup_companies()
	setup_items()
	for company in COMPANIES:
		receive_raw_material(company["company_name"], company["abbr"])
		bom = create_bom(company["company_name"])
		create_work_order(company["company_name"], company["abbr"], bom)
	setup_users()
	frappe.db.commit()
	print("\nSample data ready.")
	print_summary()


# ---------------------------------------------------------------------------
def setup_companies():
	for company in COMPANIES:
		if frappe.db.exists("Company", company["company_name"]):
			print(f"Company {company['company_name']} already exists")
			continue

		print(f"Creating company {company['company_name']} ...")
		frappe.get_doc(
			{
				"doctype": "Company",
				"company_name": company["company_name"],
				"abbr": company["abbr"],
				"default_currency": "INR",
				"country": "India",
				"create_chart_of_accounts_based_on": "Standard Template",
				"chart_of_accounts": "Standard with Numbers",
			}
		).insert()
		frappe.db.commit()


def setup_items():
	item_group = "Products" if frappe.db.exists("Item Group", "Products") else "All Item Groups"
	rm_group = "Raw Material" if frappe.db.exists("Item Group", "Raw Material") else item_group

	if not frappe.db.exists("Item", FINISHED_GOOD["item_code"]):
		print(f"Creating finished good {FINISHED_GOOD['item_code']} ...")
		frappe.get_doc(
			{
				"doctype": "Item",
				"item_group": item_group,
				"is_stock_item": 1,
				"include_item_in_manufacturing": 1,
				"default_material_request_type": "Manufacture",
				"item_defaults": [
					{
						"doctype": "Item Default",
						"company": c["company_name"],
						"default_warehouse": f"Finished Goods - {c['abbr']}",
					}
					for c in COMPANIES
				],
				**FINISHED_GOOD,
			}
		).insert()

	for raw in RAW_MATERIALS:
		if frappe.db.exists("Item", raw["item_code"]):
			continue
		print(f"Creating raw material {raw['item_code']} ...")
		frappe.get_doc(
			{
				"doctype": "Item",
				"item_code": raw["item_code"],
				"item_name": raw["item_name"],
				"stock_uom": raw["stock_uom"],
				"item_group": rm_group,
				"is_stock_item": 1,
				"include_item_in_manufacturing": 1,
				"item_defaults": [
					{
						"doctype": "Item Default",
						"company": c["company_name"],
						"default_warehouse": f"Stores - {c['abbr']}",
					}
					for c in COMPANIES
				],
			}
		).insert()


def receive_raw_material(company: str, abbr: str):
	"""Opening stock, so the BOM has a valuation rate and production can run."""
	warehouse = f"Stores - {abbr}"
	existing = frappe.db.exists(
		"Stock Entry",
		{"company": company, "purpose": "Material Receipt", "remarks": ("like", "%outpost_ops demo%")},
	)
	if existing:
		print(f"Raw material already received for {company}")
		return

	print(f"Receiving raw material into {warehouse} ...")
	entry = frappe.get_doc(
		{
			"doctype": "Stock Entry",
			"stock_entry_type": "Material Receipt",
			"purpose": "Material Receipt",
			"company": company,
			"posting_date": add_days(nowdate(), -7),
			"set_posting_time": 1,
			"remarks": "outpost_ops demo opening stock",
			"items": [
				{
					"item_code": raw["item_code"],
					"qty": raw["qty_per_unit"] * 5000,
					"t_warehouse": warehouse,
					"basic_rate": raw["rate"],
					"uom": raw["stock_uom"],
					"stock_uom": raw["stock_uom"],
					"conversion_factor": 1,
				}
				for raw in RAW_MATERIALS
			],
		}
	)
	entry.insert()
	entry.submit()
	frappe.db.commit()


def create_bom(company: str) -> str:
	existing = frappe.db.get_value(
		"BOM", {"item": FINISHED_GOOD["item_code"], "company": company, "docstatus": 1}, "name"
	)
	if existing:
		print(f"BOM already exists for {company}: {existing}")
		return existing

	print(f"Creating BOM for {company} ...")
	bom = frappe.get_doc(
		{
			"doctype": "BOM",
			"item": FINISHED_GOOD["item_code"],
			"company": company,
			"quantity": 1,
			"currency": "INR",
			"is_active": 1,
			"is_default": 1,
			"with_operations": 0,
			"rm_cost_as_per": "Valuation Rate",
			"items": [
				{
					"item_code": raw["item_code"],
					"qty": raw["qty_per_unit"],
					"uom": raw["stock_uom"],
					"stock_uom": raw["stock_uom"],
					"rate": raw["rate"],
				}
				for raw in RAW_MATERIALS
			],
		}
	)
	bom.insert()
	bom.submit()
	frappe.db.commit()
	return bom.name


def create_work_order(company: str, abbr: str, bom: str) -> str:
	existing = frappe.db.get_value(
		"Work Order",
		{"company": company, "production_item": FINISHED_GOOD["item_code"], "docstatus": 1, "qty": 1000},
		"name",
	)
	if existing:
		print(f"Work Order already exists for {company}: {existing}")
		return existing

	print(f"Creating Work Order for {company} ...")
	wo = frappe.get_doc(
		{
			"doctype": "Work Order",
			"production_item": FINISHED_GOOD["item_code"],
			"bom_no": bom,
			"qty": 1000,
			"company": company,
			"source_warehouse": f"Stores - {abbr}",
			"wip_warehouse": f"Work In Progress - {abbr}",
			"fg_warehouse": f"Finished Goods - {abbr}",
			"transfer_material_against": "Work Order",
			"planned_start_date": nowdate() + " 09:00:00",
		}
	)
	wo.insert()
	wo.submit()
	frappe.db.commit()
	return wo.name


def setup_users():
	for user in USERS:
		if not frappe.db.exists("User", user["email"]):
			print(f"Creating user {user['email']} ...")
			doc = frappe.get_doc(
				{
					"doctype": "User",
					"email": user["email"],
					"first_name": user["first_name"],
					"last_name": user["last_name"],
					"send_welcome_email": 0,
					"new_password": "OutpostOps@2026",
					"roles": [{"role": role} for role in user["roles"]],
				}
			)
			doc.insert(ignore_permissions=True)

		# A User Permission is what makes company isolation real for this user.
		if not frappe.db.exists(
			"User Permission", {"user": user["email"], "allow": "Company", "for_value": user["company"]}
		):
			frappe.get_doc(
				{
					"doctype": "User Permission",
					"user": user["email"],
					"allow": "Company",
					"for_value": user["company"],
					"apply_to_all_doctypes": 1,
				}
			).insert(ignore_permissions=True)
	frappe.db.commit()


def print_summary():
	print("\nCompanies      :", frappe.get_all("Company", pluck="name"))
	print("Work Orders    :")
	for wo in frappe.get_all(
		"Work Order",
		filters={"docstatus": 1},
		fields=["name", "company", "production_item", "qty", "produced_qty", "status"],
	):
		print(f"   {wo.name}  {wo.company}  {wo.production_item}  qty={wo.qty}  status={wo.status}")
	print("Users          :", [u["email"] for u in USERS], "password: OutpostOps@2026")
