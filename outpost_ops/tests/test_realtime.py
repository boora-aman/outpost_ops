# Copyright (c) 2026, Aman Boora and contributors
# For license information, please see license.txt
"""Realtime production events.

Actual socket delivery belongs to Frappe's Node server and is verified in the
browser; what is tested here is everything we are responsible for: that an event
is published at all, that it is scoped so it cannot leak across companies, and
that a client cannot subscribe to a company it may not see.
"""

from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from outpost_ops.batch_ops.api import assign_batch
from outpost_ops.shopfloor.api import record_production
from outpost_ops.shopfloor.realtime import EVENT, LIST_EVENT, WATCHED_DOCTYPE, get_subscriptions
from outpost_ops.tests.utils import (
	OTHER_COMPANY,
	TEST_COMPANY,
	ensure_default_numbering_rule,
	ensure_test_stock,
	make_work_order,
)


class TestRealtime(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		ensure_default_numbering_rule()
		ensure_test_stock()
		frappe.db.commit()

	def setUp(self):
		frappe.set_user("Administrator")
		self.work_order = make_work_order(qty=500)

	def tearDown(self):
		frappe.set_user("Administrator")

	def test_recording_production_publishes_an_event(self):
		assign_batch(work_order=self.work_order, qty=100)

		with patch("frappe.publish_realtime") as publish:
			record_production(work_order=self.work_order, qty=100)

		self.assertTrue(publish.called, "no realtime event was published")

		events = [call.kwargs for call in publish.call_args_list if call.kwargs.get("event") == EVENT]
		self.assertTrue(events, f"expected {EVENT}, got {publish.call_args_list}")

		# Document-scoped announcement, for tablets watching this Work Order.
		doc_scoped = [e for e in events if e.get("docname") == self.work_order]
		self.assertTrue(doc_scoped, "event was not scoped to the Work Order document")
		self.assertEqual(doc_scoped[0]["doctype"], "Work Order")

		# Doctype-room nudge, for the list screen.
		from frappe.realtime import get_doctype_room

		nudges = [call.kwargs for call in publish.call_args_list if call.kwargs.get("event") == LIST_EVENT]
		self.assertTrue(nudges, "list screens were never nudged")
		self.assertEqual(nudges[0]["room"], get_doctype_room(WATCHED_DOCTYPE))

	def test_list_nudge_reveals_nothing(self):
		"""Every user with read access to Work Order hears the nudge, so it must
		carry no company, quantity or item data."""
		assign_batch(work_order=self.work_order, qty=100)

		with patch("frappe.publish_realtime") as publish:
			record_production(work_order=self.work_order, qty=100)

		nudge = next(
			call.kwargs["message"]
			for call in publish.call_args_list
			if call.kwargs.get("event") == LIST_EVENT
		)
		self.assertEqual(nudge, {"doctype": WATCHED_DOCTYPE})

	def test_events_are_announced_only_after_commit(self):
		"""Announcing before the data is durable would make clients read stale state."""
		assign_batch(work_order=self.work_order, qty=100)

		with patch("frappe.publish_realtime") as publish:
			record_production(work_order=self.work_order, qty=100)

		for call in publish.call_args_list:
			if call.kwargs.get("event") == EVENT:
				self.assertTrue(call.kwargs.get("after_commit"), "event published before commit")

	def test_event_payload_carries_the_progress_numbers(self):
		assign_batch(work_order=self.work_order, qty=100)

		with patch("frappe.publish_realtime") as publish:
			record_production(work_order=self.work_order, qty=100, rejected_qty=10, rejection_reason="Other")

		message = next(
			call.kwargs["message"]
			for call in publish.call_args_list
			if call.kwargs.get("event") == EVENT and call.kwargs.get("docname")
		)

		for field in (
			"work_order",
			"company",
			"status",
			"qty",
			"produced_qty",
			"rejected_qty",
			"pending_qty",
		):
			self.assertIn(field, message)

		self.assertEqual(message["work_order"], self.work_order)
		self.assertEqual(message["produced_qty"], 90)
		self.assertEqual(message["rejected_qty"], 10)

	def test_events_can_be_switched_off(self):
		"""Realtime is a setting, not a hardcoded behaviour."""
		assign_batch(work_order=self.work_order, qty=100)
		frappe.db.set_single_value("Batch Ops Settings", "realtime_enabled", 0)
		self.addCleanup(frappe.db.set_single_value, "Batch Ops Settings", "realtime_enabled", 1)

		with patch("frappe.publish_realtime") as publish:
			record_production(work_order=self.work_order, qty=100)

		outpost_events = [c for c in publish.call_args_list if c.kwargs.get("event") == EVENT]
		self.assertEqual(outpost_events, [], "events were published while disabled")

	# ------------------------------------------------------------------
	# subscription is permission-checked
	# ------------------------------------------------------------------
	def test_another_company_cannot_subscribe_to_the_document_room(self):
		"""The real gate, tested through the real gatekeeper.

		``frappe.realtime.can_subscribe_doc`` is what the socket.io server calls
		before joining a client to a document room, so this is the exact check that
		stops a Moonlight tablet from listening to Sunrise production.
		"""
		from frappe.realtime import can_subscribe_doc

		from outpost_ops.tests.test_company_isolation import MOONLIGHT_USER, ensure_scoped_users

		ensure_scoped_users()
		frappe.set_user(MOONLIGHT_USER)

		self.assertRaises(frappe.PermissionError, can_subscribe_doc, WATCHED_DOCTYPE, self.work_order)

	def test_own_company_can_subscribe_to_the_document_room(self):
		from frappe.realtime import can_subscribe_doc

		from outpost_ops.tests.test_company_isolation import SUNRISE_USER, ensure_scoped_users

		ensure_scoped_users()
		frappe.set_user(SUNRISE_USER)

		self.assertTrue(can_subscribe_doc(WATCHED_DOCTYPE, self.work_order))

	def test_subscription_plan_names_only_server_checked_rooms(self):
		plan = get_subscriptions()

		self.assertEqual(plan["doctype"], WATCHED_DOCTYPE)
		self.assertEqual(plan["subscribe_doc"], "doc_subscribe")
		self.assertEqual(plan["subscribe_doctype"], "doctype_subscribe")
