# Scaling note

> Requirement: *"A short note (half a page) on how you'd scale this solution given
> the multi-location, high-user-volume systems you've described on your CV."*

Baseline from my production work: 6+ live deployments, 150+ daily users, one fuel
retail system across 3 locations doing 150–200 transactions a day. What follows is
what I would change, in the order I would change it.

## 1. The contention point is the batch counter, and it is already the right shape

Every shop-floor "Start Production" tap serialises on one row. That is deliberate,
but it must stay *narrow*: the counter key is scoped by exactly the tokens in the
format, so a per-item format means one lock per item and ten lines producing ten
products never queue behind each other. A single global `BATCH-{#####}` format would
serialise the whole plant — so at multi-location scale I would make `{ABBR}` or a
location token mandatory in the numbering rule, which turns one hot row into one row
per site.

The second contention point is not ours: `tabSeries`, the single row Frappe
increments to name *any* document. Under load MariaDB aborts locking reads on it
(error 1020, see [concurrency.md](concurrency.md)). Our writes already retry with
full jitter. Above roughly 20 concurrent submissions per second I would move the hot
shop-floor documents to hash-based or date-prefixed naming to stop sharing that row
at all.

## 2. Read load moves off the transactional path

The shop-floor list screen polls nothing — it repaints on a socket nudge and
re-fetches one Work Order. That already keeps read volume proportional to *changes*
rather than to tablets. At 3+ locations I would add:

* a read replica for dashboards and reports (HR Central, yield reports), leaving the
  primary for transactions;
* Redis caching of `get_work_orders` per company with a 5–10 second TTL, invalidated
  by the same realtime event that repaints the client — the numbers are already
  "hint, then re-fetch", so a short TTL changes nothing about correctness;
* `frappe.db.get_cached_value` for the masters read on every production entry (Item,
  numbering rule, settings), which is already used for the settings and template docs.

## 3. Workers, queues and the depreciation/escalation jobs

Per bench: separate `short`, `default` and `long` queues with their own worker
counts; stock reposting and depreciation runs belong in `long`. The SLA escalation
job iterates open boarding tasks — fine at hundreds, so at tens of thousands I would
batch it by company and page it, and move the notification sending into a queued
job so one dead mail server cannot slow the run (it is already wrapped so a mail
failure does not abort the sweep).

## 4. Multi-location topology

For 3–10 locations under one legal entity: one site, warehouses per location, and
User Permissions per location on top of the company isolation already implemented.
The isolation layer generalises directly — it is `permission_query_conditions` plus a
document-level check, so adding a Location dimension is the same three lines.

For separate legal entities or independent uptime requirements: one site per entity
behind an nginx-level router, with the counter and the batch numbering rules living
inside each site. The one thing that does **not** survive sharding is the row lock —
locks are per-database, so if batch numbers ever have to be globally unique across
sites, the counter has to move to one authoritative service (a small Frappe site, or
Redis `INCR` with the format rendered locally). I would resist that requirement
first: a site prefix in the format is cheaper and removes the need entirely.

## 5. Realtime at volume

One Node socket.io process per bench is the default and holds a few thousand idle
connections comfortably. Beyond that: run socket.io with `cluster`/PM2 and point it
at the same Redis, since Frappe already publishes events *through* Redis rather than
in-process. Because the client treats events as hints and re-fetches, a dropped or
delayed message degrades to a slightly stale tile — never to wrong data — so this
layer can be scaled or restarted without a correctness story.

## 6. What I would measure before changing anything

Slow-query log on the primary, `SHOW ENGINE INNODB STATUS` for lock waits (that is
where the counter would show up), queue depth per worker, and p95 on
`record_production`. On the fuel-retail system the actual bottleneck turned out to be
report queries on the transactional database, not the write path — which is why the
read replica is first on this list and micro-optimising the lock is last.
