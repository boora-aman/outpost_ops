# Concurrency: which locking mechanism, and why

> Requirement: *"Simulate two shop-floor users starting production against the same
> Work Order and requesting a Batch Number within the same second. Prove with an
> automated test that no duplicate/overlapping batch numbers or over-allocated
> quantities can result, and state which locking mechanism you used and why."*

## The two invariants at risk

Reserving a batch is a read-modify-write over shared state, so both of these can
break under concurrency:

1. **Batch number uniqueness.** Two callers read `last_value = 41`, both compute
   `42`, both try to save `MJ-20260811-0042`.
2. **Work Order quantity.** Two callers read "0 of 1000 reserved", both check
   `600 ≤ 1000`, both save. 1200 units are now promised by a 1000-unit order.

Both failures come from the same gap: between reading and writing, the value read
stopped being true.

## Mechanism: pessimistic row locking (`SELECT ... FOR UPDATE`)

Two rows are locked, always in this order:

| Order | Row | Guards |
|---|---|---|
| 1 | `Work Order` | quantity over-allocation |
| 2 | `Batch Number Counter` (one row per numbering scope) | duplicate batch numbers |

In code (`batch_ops/doctype/production_batch_assignment`, `batch_ops/batch_number.py`):

```python
# lock 1 -- reserve_qty_against_work_order()
wo_qty = frappe.db.get_value("Work Order", self.work_order, "qty", for_update=True)
...
# lock 2 -- issue_batch_id() -> _next_serial()
last = frappe.db.get_value("Batch Number Counter", counter_key, "last_value", for_update=True)
```

`for_update=True` compiles to `SELECT ... FOR UPDATE`. The second transaction
blocks on the row until the first commits, then reads the already-updated value —
so its `600 ≤ available` check sees `available = 400` and fails loudly instead of
silently over-committing.

**Fixed lock order is deliberate.** Two transactions that acquire the same two
locks in opposite orders deadlock. Every path that needs both takes the Work Order
first, then the counter.

### Why pessimistic rather than optimistic

* The contended section is sub-millisecond, and only a handful of operators ever
  work one Work Order, so the expected wait is negligible.
* Correctness is absolute: a duplicate batch number in a food or pharma plant is a
  recall-traceability failure, not a cosmetic bug.
* An optimistic scheme (write, detect conflict, retry) has the same worst case
  *plus* wasted work, and can starve one caller indefinitely.

A short block beats a retry storm here.

## Why the counter is a separate DocType

`Batch Number Counter` holds one row per *reset scope*, keyed by exactly the
tokens present in the format (`{ITEM}`, `{ABBR}`, `{WO}`) plus the reset bucket
(day/month/year). Consequences:

* The lock is as narrow as possible — reserving a batch for Item A never blocks
  Item B.
* Every varying part of the rendered name is part of the key, so the format cannot
  produce a collision the counter is blind to.
* A reset that *would* re-issue an existing number is rejected at configuration
  time (`Reset Counter On = Daily` with no `{DD}` token) rather than discovered in
  production.

## Layer 2: the database as the last word

`Batch.name` is the primary key and `Batch Number Counter.counter_key` is unique.
If application logic were ever bypassed, MariaDB itself refuses the duplicate.
Locks prevent the race; constraints make its consequences impossible.

## Layer 3: bounded retry — and why it is not optional on MariaDB

The concurrency suite exposed something the plain "just lock it" story misses.
MariaDB under `REPEATABLE READ` **aborts** a locking read of a row that a
concurrent transaction has modified since our snapshot began:

```
(1020, "Record has changed since last read in table 'tabSeries'")
```

`tabSeries` is Frappe's naming-series counter — *one row shared by every
naming-series document in the system*, incremented while our transaction is
already open. So this is a platform-wide hot spot, not something this schema
introduced, and it is reachable by any concurrent insert in any Frappe app.

Nothing about it means a business rule was violated; it means "your transaction
lost, start over". So `utils/concurrency.py` wraps the whole operation:

```python
assign_batch()            # whitelisted endpoint
  └── retry_on_lock_conflict(_assign_batch, ...)
        ├── QueryDeadlockError / QueryTimeoutError -> rollback, jittered sleep, rebuild, retry
        └── ValidationError (over-allocation)      -> raised immediately, never retried
```

Three details that matter:

* **The retry is at the request boundary, not inside the controller.** After a
  rollback every document built in the failed attempt is stale, so only the caller
  can legitimately start again — which is why the endpoint takes plain arguments
  and constructs the document inside the retried function.
* **Full jitter** (`sleep(random.uniform(0, min(cap, base * 2**attempt)))`).
  Plain exponential backoff keeps synchronised callers synchronised: they sleep
  the same duration and collide again. Spreading them out is what clears
  contention.
* **Business errors are never retried.** Over-allocation would fail identically
  on every attempt; retrying it would only make the refusal slower.

## The proof

`outpost_ops/tests/test_batch_concurrency.py`. Each simulated operator runs in its
own thread **with its own database connection** (`frappe.init` + `frappe.connect`
inside the thread) and all threads are released together by a
`threading.Barrier`.

> The separate connection is the whole test. Threads sharing one connection share
> one transaction — the race never happens, and the test would pass while proving
> nothing.

| Test | Scenario | Asserted |
|---|---|---|
| `test_over_allocation_is_impossible` | two users, 600 each, WO of 1000 | exactly one succeeds; the other gets the business message; `Σ reserved = 600 ≤ 1000` |
| `test_no_duplicate_batch_numbers_under_load` | eight users, 100 each, WO of 1000 | all eight succeed with **eight distinct** batch numbers |
| `test_partial_production_split_without_double_assignment` | 400 / 350 / 250 concurrently | sum lands exactly on 1000; a further 1-unit request is refused |
| `test_serials_are_contiguous_after_concurrent_load` | six users at once | counter advances exactly six times — no gap (burned serial), no repeat (failed lock) |

Verified stable across repeated runs, not a single lucky pass.

One subtlety inside the tests themselves: after the threads commit, the test's own
connection is still in `REPEATABLE READ` and would keep serving its pre-thread
snapshot. `refresh_snapshot()` ends that transaction before asserting — otherwise
every assertion reads stale data and the suite reports comfortable nonsense.

## Known limits

* Correctness relies on a transactional engine — **InnoDB**, which is what the
  DocTypes declare. MyISAM would silently drop the guarantee.
* Under sustained heavy contention a caller can still exhaust its retries and be
  asked to try again. That is a deliberate ceiling: bounded work per request, with
  a clear message, rather than an unbounded wait.
* Locks are per-database. A multi-database sharded deployment would need the
  counter to live in one authoritative place (see `docs/scaling.md`).
