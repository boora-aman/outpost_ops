# Copyright (c) 2026, Aman Boora and contributors
# For license information, please see license.txt
"""Concurrency proof for pre-production batch assignment.

The requirement: two shop-floor users starting production against the same Work
Order within the same second must not be able to produce duplicate/overlapping
batch numbers or over-allocate quantity.

How the proof is constructed
----------------------------
Each simulated user runs in its own thread **with its own database connection**
(``frappe.init`` + ``frappe.connect`` inside the thread). That detail is the whole
test: threads sharing one connection would also share one transaction, the race
would never happen, and the test would pass while proving nothing.

A ``threading.Barrier`` releases every thread at the same instant, so the
read-modify-write windows genuinely overlap.

Because the threads commit for real, these tests cannot rely on the usual
per-test rollback and clean up after themselves explicitly.
"""

import threading

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import flt, nowdate

from outpost_ops.batch_ops.api import assign_batch
from outpost_ops.batch_ops.doctype.production_batch_assignment.production_batch_assignment import (
	get_assigned_qty,
)
from outpost_ops.tests.utils import (
	TEST_COMPANY,
	cleanup_work_order,
	ensure_default_numbering_rule,
	ensure_test_stock,
	make_work_order,
)

TIMEOUT = 60


def request_batch_in_thread(site: str, sites_path: str, work_order: str, qty: float, barrier, results, index):
	"""One simulated shop-floor user, on its own connection."""
	frappe.init(site=site, sites_path=sites_path)
	frappe.connect()
	frappe.set_user("Administrator")

	try:
		# Everybody waits here, then goes at once.
		barrier.wait(timeout=TIMEOUT)

		# The same whitelisted endpoint a tablet calls -- retry behaviour included.
		result = assign_batch(work_order=work_order, qty=qty, manufacturing_date=nowdate())
		frappe.db.commit()
		results[index] = {
			"ok": True,
			"batch": result["batch"],
			"qty": flt(result["qty"]),
			"name": result["name"],
		}
	except Exception as exc:
		frappe.db.rollback()
		results[index] = {"ok": False, "error": str(exc), "type": type(exc).__name__}
	finally:
		frappe.destroy()


class TestBatchConcurrency(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		ensure_default_numbering_rule()
		ensure_test_stock()
		frappe.db.commit()
		cls.site = frappe.local.site
		cls.sites_path = frappe.local.sites_path
		cls.created_work_orders = []

	@classmethod
	def tearDownClass(cls):
		frappe.db.commit()  # end this connection's read snapshot before cleaning up
		for work_order in cls.created_work_orders:
			try:
				cleanup_work_order(work_order)
			except Exception as exc:  # cleanup must not mask a test result
				print(f"cleanup of {work_order} failed: {exc}")
				frappe.db.rollback()
		super().tearDownClass()

	def refresh_snapshot(self):
		"""Start a new read snapshot.

		The threads committed on their own connections. This connection is in
		REPEATABLE READ, so without ending its transaction it would keep serving
		the snapshot taken before the threads ran -- and every assertion below
		would read stale data.
		"""
		frappe.db.commit()

	# ------------------------------------------------------------------
	def run_concurrently(self, work_order: str, quantities: list[float]) -> list[dict]:
		"""Fire one thread per quantity, all released together."""
		count = len(quantities)
		barrier = threading.Barrier(count, timeout=TIMEOUT)
		results: list[dict | None] = [None] * count

		threads = [
			threading.Thread(
				target=request_batch_in_thread,
				args=(self.site, self.sites_path, work_order, quantities[i], barrier, results, i),
				name=f"operator-{i}",
			)
			for i in range(count)
		]

		for thread in threads:
			thread.start()
		for thread in threads:
			thread.join(timeout=TIMEOUT * 2)
			self.assertFalse(thread.is_alive(), f"{thread.name} did not finish -- possible deadlock")

		self.refresh_snapshot()
		return results

	def new_work_order(self, qty: float = 1000) -> str:
		work_order = make_work_order(qty=qty)
		frappe.db.commit()  # threads run on other connections and must see it
		self.created_work_orders.append(work_order)
		return work_order

	# ------------------------------------------------------------------
	def test_over_allocation_is_impossible(self):
		"""Two users, 600 each, against a Work Order of 1000.

		Exactly one may win. The loser must be refused, not silently allowed.
		"""
		work_order = self.new_work_order(qty=1000)

		results = self.run_concurrently(work_order, [600, 600])

		successes = [r for r in results if r and r["ok"]]
		failures = [r for r in results if r and not r["ok"]]

		self.assertEqual(
			len(successes),
			1,
			f"expected exactly one winner, got {len(successes)}: {results}",
		)
		self.assertEqual(len(failures), 1, f"expected exactly one refusal: {results}")

		# The refusal must be the deliberate business message, not a database crash
		# leaking through.
		self.assertIn("left to assign", frappe.utils.strip_html(failures[0]["error"]))

		assigned = get_assigned_qty(work_order)
		self.assertLessEqual(assigned, 1000, "reserved quantity exceeded the Work Order")
		self.assertEqual(assigned, 600)

	def test_no_duplicate_batch_numbers_under_load(self):
		"""Eight users at once, each reserving 100 of a 1000 Work Order.

		All eight fit, so all eight must succeed -- with eight *different* batch
		numbers. This is the duplicate-number half of the race.
		"""
		work_order = self.new_work_order(qty=1000)

		results = self.run_concurrently(work_order, [100] * 8)

		failures = [r for r in results if r and not r["ok"]]
		self.assertEqual(failures, [], f"no request should have been refused: {failures}")

		batches = [r["batch"] for r in results if r and r["ok"]]
		self.assertEqual(len(batches), 8)
		self.assertEqual(
			len(set(batches)),
			8,
			f"duplicate batch numbers were issued: {sorted(batches)}",
		)

		# Every batch is a real, distinct Batch document.
		self.assertEqual(len(frappe.get_all("Batch", filters={"name": ("in", batches)})), 8)
		self.assertEqual(get_assigned_qty(work_order), 800)

	def test_partial_production_split_without_double_assignment(self):
		"""1000 units split across three concurrent batches of 400/350/250.

		The sum lands exactly on the Work Order quantity and a fourth request has
		nothing left to take.
		"""
		work_order = self.new_work_order(qty=1000)

		results = self.run_concurrently(work_order, [400, 350, 250])
		self.assertTrue(all(r and r["ok"] for r in results), f"all three should fit: {results}")

		self.assertEqual(get_assigned_qty(work_order), 1000)
		self.assertEqual(len({r["batch"] for r in results}), 3)

		# Nothing left: a fourth reservation of even 1 unit must fail.
		leftover = self.run_concurrently(work_order, [1])
		self.assertFalse(leftover[0]["ok"])
		self.assertIn("left to assign", frappe.utils.strip_html(leftover[0]["error"]))

	def test_serials_are_contiguous_after_concurrent_load(self):
		"""The counter must be incremented once per issued batch -- no gaps, no reuse.

		A gap would mean a serial was burned; a repeat would mean the lock failed.
		"""
		work_order = self.new_work_order(qty=1000)

		before = get_counter_value()
		results = self.run_concurrently(work_order, [50] * 6)
		after = get_counter_value()

		self.assertTrue(all(r and r["ok"] for r in results))
		self.assertEqual(
			after - before,
			6,
			"counter must advance exactly once per batch issued",
		)


def get_counter_value() -> int:
	"""Current serial on the exact counter row these tests will advance.

	Resolved through the numbering rule rather than pattern-matched: several
	counter rows can mention the same item (one per rule and reset period), and
	picking "the most recently modified" one silently measured the wrong row.
	"""
	from outpost_ops.batch_ops.batch_number import get_counter_state
	from outpost_ops.setup.demo_data import FINISHED_GOOD

	return get_counter_state(
		item_code=FINISHED_GOOD["item_code"],
		company=TEST_COMPANY,
		manufacturing_date=nowdate(),
	)["last_value"]
