# Copyright (c) 2026, Aman Boora and contributors
# For license information, please see license.txt
"""Retry helper for lock conflicts.

Row locking (see ``outpost_ops.batch_ops.batch_number``) protects the *invariant*:
no duplicate batch number, no over-allocated Work Order. It does not, on its own,
guarantee a pleasant *outcome* for the user, because MariaDB can abort a
transaction that was merely unlucky:

* ``ER_LOCK_DEADLOCK`` -- two transactions each hold what the other wants.
* ``ER_CHECKREAD`` (1020, "Record has changed since last read") -- under
  REPEATABLE READ, a locking read of a row that a concurrent transaction has
  modified since our snapshot began is aborted rather than served the new version.

Frappe maps both onto ``QueryDeadlockError``. The second one is not hypothetical:
the concurrency suite in ``tests/test_batch_concurrency.py`` triggers it reliably
on ``tabSeries``, the single row Frappe increments to name a document -- and
*every* naming-series document in the system shares that row, so this is a
platform-wide hot spot, not something our schema caused.

Neither abort means the business rule was violated; it means "your transaction
lost, start again". So the fix belongs here, at the request boundary: roll back,
wait a jittered moment, rebuild the document from scratch and retry. Only the
caller can do this, which is why the retry wraps the whole operation rather than
sitting inside the document controller.

Business errors (``ValidationError`` from an over-allocated Work Order) are never
retried -- retrying them would just fail again, more slowly.
"""

import random
import time
from collections.abc import Callable

import frappe

LOCK_ERRORS = (frappe.QueryDeadlockError, frappe.QueryTimeoutError)

DEFAULT_RETRIES = 8
BASE_DELAY = 0.05  # seconds
MAX_DELAY = 1.5  # seconds -- a shop-floor tap must still feel responsive


def retry_on_lock_conflict(
	operation: Callable,
	*args,
	retries: int = DEFAULT_RETRIES,
	base_delay: float = BASE_DELAY,
	**kwargs,
):
	"""Run ``operation`` again if the database aborts it over a lock conflict.

	``operation`` must build everything it touches internally: after a rollback,
	documents created in the failed attempt are stale and cannot be reused.

	Backoff is exponential with jitter, so retried requests spread out instead of
	colliding again in lockstep.
	"""
	last_error = None

	for attempt in range(retries + 1):
		try:
			return operation(*args, **kwargs)
		except LOCK_ERRORS as error:
			last_error = error
			frappe.db.rollback()

			if attempt == retries:
				break

			# Full jitter: sleep anywhere in [0, capped exponential window]. Plain
			# exponential backoff keeps synchronised callers synchronised -- they
			# all wake together and collide again. Spreading them out is what
			# actually clears the contention.
			window = min(MAX_DELAY, base_delay * (2**attempt))
			time.sleep(random.uniform(0, window))

	# Logged once, on giving up. Logging every attempt would write a row inside a
	# transaction we are about to roll back, and bury the real incidents.
	frappe.log_error(
		title="Outpost Ops: lock conflict not resolved",
		message=f"gave up after {retries} retries: {last_error}",
	)

	frappe.throw(
		frappe._("The system was busy and could not complete this action. Please try again.")
		+ f"<br><small>{last_error}</small>",
		title=frappe._("Please Retry"),
	)
