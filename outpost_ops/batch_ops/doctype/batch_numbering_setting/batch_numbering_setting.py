# Copyright (c) 2026, Aman Boora and contributors
# For license information, please see license.txt

import re

import frappe
from frappe import _
from frappe.model.document import Document

SERIAL_TOKEN = re.compile(r"\{(#+)\}")

SUPPORTED_TOKENS = {
	"{####}",
	"{YYYY}",
	"{YY}",
	"{MM}",
	"{DD}",
	"{ITEM}",
	"{ITEM_GROUP}",
	"{ABBR}",
	"{WO}",
}


class BatchNumberingSetting(Document):
	def validate(self):
		self.validate_format()
		self.validate_scope()

	def validate_format(self):
		if not SERIAL_TOKEN.search(self.batch_format or ""):
			frappe.throw(
				_("Batch Format must contain a serial token such as {0}.").format("<code>{####}</code>")
				+ " "
				+ _("The running serial is what makes a batch number unique."),
				title=_("Serial Token Missing"),
			)

		# Reject unknown {TOKENS} early instead of silently emitting them literally.
		for token in re.findall(r"\{[^{}]+\}", self.batch_format):
			if SERIAL_TOKEN.fullmatch(token):
				continue
			if token not in SUPPORTED_TOKENS:
				frappe.throw(
					_("Unknown token {0} in Batch Format.").format(f"<code>{token}</code>"),
					title=_("Invalid Batch Format"),
				)

		self.validate_reset_tokens()

		if self.padding and self.padding < 0:
			frappe.throw(_("Serial Padding cannot be negative."))

		if self.start_from is None or self.start_from < 0:
			self.start_from = 1

	def validate_reset_tokens(self):
		"""A counter that resets must carry the matching date tokens.

		Otherwise the reset itself creates duplicates: format ``B-{####}`` with a
		daily reset issues ``B-0001`` today and ``B-0001`` again tomorrow.
		"""
		fmt = self.batch_format or ""
		has_year = "{YYYY}" in fmt or "{YY}" in fmt
		requirements = {
			"Yearly": ([has_year], _("a year token ({YYYY} or {YY})")),
			"Monthly": ([has_year, "{MM}" in fmt], _("year and month tokens")),
			"Daily": ([has_year, "{MM}" in fmt, "{DD}" in fmt], _("year, month and day tokens")),
		}

		requirement = requirements.get(self.reset_counter_on)
		if requirement and not all(requirement[0]):
			frappe.throw(
				_("Reset Counter On {0} requires {1} in the Batch Format.").format(
					frappe.bold(_(self.reset_counter_on)), requirement[1]
				)
				+ " "
				+ _("Without them the serial would restart onto numbers already used."),
				title=_("Format Cannot Reset Safely"),
			)

	def validate_scope(self):
		if self.applies_to == "Item Group":
			self.item = None
		elif self.applies_to == "Item":
			self.item_group = None
		else:
			self.item = None
			self.item_group = None

	@property
	def serial_width(self) -> int:
		"""Zero-padding width for the running serial."""
		if self.padding:
			return int(self.padding)
		match = SERIAL_TOKEN.search(self.batch_format or "")
		return len(match.group(1)) if match else 4
