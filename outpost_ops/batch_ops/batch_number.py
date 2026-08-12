# Copyright (c) 2026, Aman Boora and contributors
# For license information, please see license.txt
"""Batch number generation.

Design notes (the "which locking mechanism and why" answer)
----------------------------------------------------------
Issuing a batch number is a read-modify-write on a shared counter, so it is a
textbook race condition: two shop-floor users pressing "Start Production" in the
same second would both read the same ``last_value`` and both compute the same
next serial.

We close it with **pessimistic row locking** -- ``SELECT ... FOR UPDATE`` on the
single ``Batch Number Counter`` row that owns the sequence
(``frappe.db.get_value(..., for_update=True)``). The second transaction blocks on
that row until the first commits, then reads the already-incremented value.

Three layers, deliberately:

1. ``FOR UPDATE`` row lock -- prevents the race happening at all.
2. ``Batch.name`` primary key + unique ``counter_key`` -- the database itself
   refuses a duplicate even if application code is bypassed.
3. A bounded retry around the duplicate error -- converts the residual race
   (someone hand-creating a batch with our next number) into a fresh serial
   instead of a traceback.

Why pessimistic rather than optimistic retry: the contended section is
sub-millisecond, the number of concurrent shop-floor users per Work Order is tiny,
and the correctness requirement is absolute. A short block is strictly better
than a retry storm that can still starve a user. See ``docs/concurrency.md``.

Lock ordering
-------------
Callers that also need to validate quantity against the Work Order must take the
**Work Order row lock first, then the counter row lock** -- always in that order.
Consistent ordering is what keeps two concurrent assignments from deadlocking.
"""

import re

import frappe
from frappe import _
from frappe.utils import cint, getdate, nowdate

MAX_DUPLICATE_RETRIES = 5

SERIAL_TOKEN = re.compile(r"\{(#+)\}")

# Specificity of a matching rule, used only to break ties when two enabled rules
# carry the same priority. A rule naming the exact item beats a group rule.
SPECIFICITY = {"Item": 3, "Item Group": 2, "All Items": 1}


# ---------------------------------------------------------------------------
# Rule resolution
# ---------------------------------------------------------------------------
def resolve_numbering_setting(item_code: str, company: str | None = None) -> str:
	"""Return the name of the Batch Numbering Setting that governs ``item_code``.

	Matching rules, in order of decreasing weight:
	  1. explicit ``priority`` on the rule (highest wins)
	  2. specificity: Item > Item Group > All Items
	  3. a company-specific rule beats a company-agnostic one
	"""
	item_group = frappe.db.get_value("Item", item_code, "item_group")

	rules = frappe.get_all(
		"Batch Numbering Setting",
		filters={"enabled": 1},
		fields=["name", "applies_to", "item", "item_group", "restrict_to_company", "priority"],
	)

	candidates = []
	for rule in rules:
		if rule.restrict_to_company and company and rule.restrict_to_company != company:
			continue
		if rule.applies_to == "Item" and rule.item != item_code:
			continue
		if rule.applies_to == "Item Group" and not _item_group_matches(rule.item_group, item_group):
			continue
		candidates.append(rule)

	if not candidates:
		frappe.throw(
			_("No enabled Batch Numbering Setting matches Item {0}.").format(frappe.bold(item_code))
			+ " "
			+ _("Create one, or enable the default rule."),
			title=_("Batch Numbering Not Configured"),
		)

	candidates.sort(
		key=lambda r: (
			cint(r.priority),
			SPECIFICITY.get(r.applies_to, 0),
			1 if r.restrict_to_company else 0,
			r.name,
		),
		reverse=True,
	)
	return candidates[0].name


def _item_group_matches(rule_group: str, item_group: str | None) -> bool:
	"""True if ``item_group`` is ``rule_group`` or nested under it.

	Item Group is a nested set (lft/rgt), so a rule on "Food" also covers
	"Food > Beverages > Juice" without listing every child.
	"""
	if not rule_group or not item_group:
		return False
	if rule_group == item_group:
		return True

	bounds = frappe.db.get_value("Item Group", rule_group, ["lft", "rgt"], as_dict=True)
	child = frappe.db.get_value("Item Group", item_group, ["lft", "rgt"], as_dict=True)
	if not bounds or not child:
		return False
	return bounds.lft < child.lft and child.rgt < bounds.rgt


# ---------------------------------------------------------------------------
# Counter scoping
# ---------------------------------------------------------------------------
def _reset_bucket(reset_on: str, mfg_date) -> str:
	"""The part of the counter key that makes the serial restart."""
	date = getdate(mfg_date or nowdate())
	if reset_on == "Daily":
		return date.strftime("%Y-%m-%d")
	if reset_on == "Monthly":
		return date.strftime("%Y-%m")
	if reset_on == "Yearly":
		return date.strftime("%Y")
	return "ALL"


def _counter_key(setting, context: dict) -> tuple[str, str]:
	"""Build the counter key and a human-readable scope label.

	The counter is scoped by exactly those tokens that appear in the format. If
	the format contains ``{ITEM}`` the serial runs per item; if it does not, one
	sequence is shared by every item under the rule. Either way the rendered
	string cannot collide, because every varying part of it is part of the key.
	"""
	fmt = setting.batch_format or ""
	parts = [setting.name]
	labels = [setting.name]

	if "{ITEM}" in fmt:
		parts.append(context.get("item_code") or "")
		labels.append(_("Item: {0}").format(context.get("item_code")))
	if "{ITEM_GROUP}" in fmt:
		parts.append(context.get("item_group") or "")
		labels.append(_("Item Group: {0}").format(context.get("item_group")))
	if "{ABBR}" in fmt:
		parts.append(context.get("abbr") or "")
		labels.append(_("Company: {0}").format(context.get("company")))
	if "{WO}" in fmt:
		parts.append(context.get("work_order") or "")
		labels.append(_("Work Order: {0}").format(context.get("work_order")))

	bucket = _reset_bucket(setting.reset_counter_on, context.get("manufacturing_date"))
	parts.append(bucket)
	if bucket != "ALL":
		labels.append(_("Period: {0}").format(bucket))

	return "::".join(parts), " | ".join(str(x) for x in labels)


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------
def _render(setting, serial: int, context: dict) -> str:
	date = getdate(context.get("manufacturing_date") or nowdate())
	out = setting.batch_format

	replacements = {
		"{YYYY}": date.strftime("%Y"),
		"{YY}": date.strftime("%y"),
		"{MM}": date.strftime("%m"),
		"{DD}": date.strftime("%d"),
		"{ITEM}": context.get("item_code") or "",
		"{ITEM_GROUP}": context.get("item_group") or "",
		"{ABBR}": context.get("abbr") or "",
		"{WO}": context.get("work_order") or "",
	}
	for token, value in replacements.items():
		out = out.replace(token, str(value))

	width = setting.serial_width
	return SERIAL_TOKEN.sub(str(serial).zfill(width), out)


# ---------------------------------------------------------------------------
# The locked increment
# ---------------------------------------------------------------------------
def _next_serial(setting, counter_key: str, scope_label: str) -> int:
	"""Increment and return the running serial, holding a row lock throughout.

	The lock is released only when the caller's transaction commits, so the
	serial we return cannot be handed to anybody else.
	"""
	for _attempt in range(MAX_DUPLICATE_RETRIES):
		# SELECT ... FOR UPDATE. Blocks any concurrent transaction that wants
		# this same counter row.
		last = frappe.db.get_value("Batch Number Counter", counter_key, "last_value", for_update=True)

		if last is not None:
			serial = cint(last) + 1
			frappe.db.set_value(
				"Batch Number Counter",
				counter_key,
				"last_value",
				serial,
				update_modified=False,
			)
			return serial

		# First batch for this scope: create the counter row. Two callers can
		# reach this line at once, so the unique index on counter_key is what
		# decides -- the loser rolls back to the savepoint and re-reads, at
		# which point the row exists and gets locked normally.
		save_point = "outpost_ops_counter_insert"
		frappe.db.savepoint(save_point)
		try:
			counter = frappe.get_doc(
				{
					"doctype": "Batch Number Counter",
					"counter_key": counter_key,
					"numbering_setting": setting.name,
					"scope_label": scope_label[:140],
					"last_value": cint(setting.start_from) or 1,
				}
			)
			counter.insert(ignore_permissions=True)
			return cint(counter.last_value)
		except frappe.DuplicateEntryError:
			frappe.db.rollback(save_point=save_point)
			continue

	frappe.throw(
		_("Could not reserve a batch serial for {0} after {1} attempts. Please retry.").format(
			scope_label, MAX_DUPLICATE_RETRIES
		),
		title=_("Batch Numbering Busy"),
	)


def issue_batch_id(
	item_code: str,
	company: str | None = None,
	work_order: str | None = None,
	manufacturing_date=None,
	numbering_setting: str | None = None,
) -> tuple[str, str]:
	"""Reserve and return ``(batch_id, numbering_setting)``.

	Must be called inside the transaction that will persist the Batch, so that
	an aborted save releases the reservation with it.
	"""
	setting_name = numbering_setting or resolve_numbering_setting(item_code, company)
	setting = frappe.get_cached_doc("Batch Numbering Setting", setting_name)

	item_group = frappe.db.get_value("Item", item_code, "item_group")
	abbr = frappe.db.get_value("Company", company, "abbr") if company else None

	context = {
		"item_code": item_code,
		"item_group": item_group,
		"company": company,
		"abbr": abbr,
		"work_order": work_order,
		"manufacturing_date": manufacturing_date,
	}

	counter_key, scope_label = _counter_key(setting, context)

	for _attempt in range(MAX_DUPLICATE_RETRIES):
		serial = _next_serial(setting, counter_key, scope_label)
		batch_id = _render(setting, serial, context)

		# Layer 3: a batch with this exact id may already exist if someone
		# created one by hand outside our numbering. Burn the serial, take the
		# next one.
		if not frappe.db.exists("Batch", batch_id):
			return batch_id, setting.name

	frappe.throw(
		_("Batch numbers produced by rule {0} keep colliding with existing batches.").format(
			frappe.bold(setting_name)
		)
		+ " "
		+ _("Check the format or the existing batch list."),
		title=_("Batch Number Collision"),
	)


def get_counter_state(
	item_code: str,
	company: str | None = None,
	manufacturing_date=None,
	work_order: str | None = None,
) -> dict:
	"""The exact counter row governing this item, and its current value.

	Exposed because "which counter is in play" is not guessable from outside --
	the key is derived from the format's tokens -- and both diagnostics and the
	concurrency tests need the precise row rather than a pattern match.
	"""
	setting_name = resolve_numbering_setting(item_code, company)
	setting = frappe.get_cached_doc("Batch Numbering Setting", setting_name)

	context = {
		"item_code": item_code,
		"item_group": frappe.db.get_value("Item", item_code, "item_group"),
		"company": company,
		"abbr": frappe.db.get_value("Company", company, "abbr") if company else None,
		"work_order": work_order,
		"manufacturing_date": manufacturing_date,
	}
	counter_key, scope_label = _counter_key(setting, context)

	return {
		"numbering_setting": setting_name,
		"counter_key": counter_key,
		"scope": scope_label,
		"last_value": cint(frappe.db.get_value("Batch Number Counter", counter_key, "last_value")),
	}


@frappe.whitelist()
def preview_batch_id(item_code: str, company: str | None = None, manufacturing_date=None) -> dict:
	"""Show what the next batch number would look like, without reserving it.

	Read-only: takes no lock and does not touch the counter, so the real number
	issued later may differ if somebody else produces in between. Used only to
	give the user a sense of the configured format.
	"""
	setting_name = resolve_numbering_setting(item_code, company)
	setting = frappe.get_cached_doc("Batch Numbering Setting", setting_name)

	context = {
		"item_code": item_code,
		"item_group": frappe.db.get_value("Item", item_code, "item_group"),
		"company": company,
		"abbr": frappe.db.get_value("Company", company, "abbr") if company else None,
		"work_order": "WO-XXXXX",
		"manufacturing_date": manufacturing_date,
	}
	counter_key, scope_label = _counter_key(setting, context)
	last = cint(frappe.db.get_value("Batch Number Counter", counter_key, "last_value"))
	next_serial = last + 1 if last else (cint(setting.start_from) or 1)

	return {
		"numbering_setting": setting_name,
		"scope": scope_label,
		"sample": _render(setting, next_serial, context),
	}
