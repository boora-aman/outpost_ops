# Implementation guide

A file-by-file account of the app: what each piece does, why it is built that way,
and which requirement it answers. Read alongside the code — every design decision
that is not obvious from the code is explained here or in a docstring.

**Contents**

1. [The app skeleton](#1-the-app-skeleton)
2. [Module: Batch Ops](#2-module-batch-ops--sections-1--6)
3. [Module: Shopfloor](#3-module-shopfloor--section-2)
4. [Module: Asset Ops](#4-module-asset-ops--sections-5--6)
5. [Module: HR Ops](#5-module-hr-ops--sections-3--4)
6. [Cross-cutting: company isolation](#6-cross-cutting-company-isolation--section-6)
7. [Setup and install](#7-setup-and-install)
8. [Patterns used throughout](#8-patterns-used-throughout)

---

## 1. The app skeleton

```
apps/outpost_ops/
├── outpost_ops/
│   ├── hooks.py                  every hook the app registers, in one place
│   ├── install.py                after_install / after_migrate
│   ├── batch_ops/                §1 batch assignment, numbering, label
│   ├── shopfloor/                §2 REST API, realtime, production log
│   ├── hr_ops/                   §3 dashboard, §4 onboarding + offboarding
│   ├── asset_ops/                §5 capitalization + audit log
│   ├── setup/                    install-time setup and sample data
│   ├── utils/                    concurrency, permissions, batch inspection
│   ├── tests/                    131 server tests
│   └── docs/                     these documents
└── shopfloor-ui/                 §2 standalone React client (separate build)
```

Four modules rather than one flat app, because the assignment has four subject
areas and a reviewer should be able to find things. `modules.txt` lists them, which
is what makes them appear as Module Defs and lets DocTypes belong to them.

### hooks.py — the app's entire contract with Frappe

| Hook | Why |
|---|---|
| `after_install`, `after_migrate` | All setup is code, so a fresh install and an upgraded site end up identical |
| `doc_events` on Stock Entry | Attach the reserved batch, enforce guards, keep assignments in step |
| `doc_events` on Work Order | Release reservations on cancel; protect the quantity |
| `doc_events` on Delivery Note / Sales Invoice / Purchase Receipt / Purchase Invoice / Stock Reconciliation | Company isolation and the provisional-batch rule apply to *every* document that can move a batch |
| `doc_events` on Employee Onboarding / Employee Separation | Expand the checklist template; stamp SLA onto Tasks |
| `permission_query_conditions` | Company isolation on reads |
| `has_permission` | Company isolation on single-document reads |
| `jinja.methods` | Label context + QR generator, for print formats |
| `scheduler_events.daily` | SLA escalation |

There is deliberately no `override_doctype_class` and no monkey-patching. Everything
is additive, so an ERPNext upgrade cannot silently drop our behaviour.

---

## 2. Module: Batch Ops — sections 1 & 6

### The problem

In stock ERPNext, the finished-goods batch is created *inside* the Manufacture Stock
Entry — i.e. after production is finished. But the batch number has to be printed on
the product label *during* production. So the number must exist earlier, and moving
it earlier creates four new risks that the module then has to close.

### DocTypes

#### `Batch Numbering Setting` — configurable formats

```
title, enabled, priority
restrict_to_company, applies_to (All Items | Item Group | Item), item_group, item
batch_format, reset_counter_on (Never|Daily|Monthly|Yearly), padding, start_from
```

* **Token formats**: `{ITEM}-{YY}{MM}{DD}-{####}`, `JUICE/{YYYY}{MM}{DD}/{###}`,
  `BATCH-{ABBR}-{#####}`. Tokens: `{####} {YYYY} {YY} {MM} {DD} {ITEM}
  {ITEM_GROUP} {ABBR} {WO}`. Unknown tokens are rejected at save time rather than
  emitted literally into a batch number.
* **A format without a serial token is rejected** — the running serial is the only
  thing that guarantees uniqueness.
* **A reset that would duplicate numbers is rejected**: `Reset Counter On = Daily`
  with no `{DD}` in the format would re-issue yesterday's numbers. Validated at
  configuration time, not discovered in production.
* **Item Group matching is nested-set aware** — a rule on "Food" also covers
  "Food > Beverages > Juice", so HR-style hierarchies work without listing children.
* **The field is `restrict_to_company`, not `company`.** Frappe auto-fills any field
  literally named `company` from the session default, which would make a blank
  "applies to all companies" rule impossible to save. The rename is the fix.

#### `Batch Number Counter` — the serial, one row per scope

`counter_key` is unique and built from *exactly the tokens that appear in the
format* plus the reset bucket:

```
"Default Production Batch Numbering::FG-JUICE-1L::ALL"
 ^ rule                              ^ item      ^ reset bucket (format has no date reset)
```

Consequences: the lock is as narrow as possible (reserving for item A never blocks
item B), and every varying part of the rendered name is part of the key, so the
format cannot produce a collision the counter is blind to.

#### `Production Batch Assignment` — the reservation

Submittable. Links Work Order → Batch, with quantity, mfg/expiry dates, company,
operator, status (`Draft → Assigned → Partially Produced → Produced`, or `Cancelled`).

`before_submit` does the whole reservation atomically:

```python
def before_submit(self):
	self.reserve_qty_against_work_order()  # lock 1: Work Order row
	self.create_batch()  # lock 2: numbering counter
	self.status = "Assigned"
```

Both locks are taken in that fixed order, always — consistent ordering is what keeps
two concurrent assignments from deadlocking on each other. See
[concurrency.md](concurrency.md) for the full argument and the proof.

`create_batch` writes a standard `Batch` with `batch_id` set explicitly, which is
what makes ERPNext use our number instead of generating one, plus our custom fields
(`custom_company`, `custom_work_order`, `custom_production_batch_assignment`,
`custom_batch_state = "Provisional"`).

Expiry is read back *from the Batch* after insert rather than trusted from our own
calculation, so the two documents can never disagree — ERPNext's `set_expiry_date`
remains the authority (mfg date + `Item.shelf_life_in_days`).

**Cancellation releases, never deletes.** `on_cancel` refuses if any quantity has
been produced or if the batch appears in any stock transaction; otherwise it
*disables* the batch and marks it `Cancelled`. A label may already be stuck on a
bottle, so the number has to stay traceable forever.

### `batch_number.py` — issuing a number

```
resolve_numbering_setting(item, company)
    ↓ rank enabled rules: priority → specificity (Item > Group > All) → company-specific
issue_batch_id(...)
    ├── _counter_key(setting, context)      derive the scope key
    ├── _next_serial(...)                   SELECT ... FOR UPDATE, +1  ← the lock
    ├── _render(setting, serial, context)   substitute tokens
    └── if the name already exists, burn the serial and take the next (bounded)
```

Three layers of defence, deliberately: the row lock prevents the race; the unique
index on `Batch.name` and `counter_key` means the database itself refuses a
duplicate; the bounded retry converts a residual collision into a fresh serial
instead of a traceback.

### `events/stock_entry.py` — wiring into ERPNext's own manufacturing

| Hook | What it does |
|---|---|
| `validate` | company isolation → attach/verify the reserved batch → provisional-batch guard |
| `on_submit` | recompute each assignment's produced qty from the ledger; publish realtime |
| `before_cancel` | **remember which batches this entry touched** |
| `on_cancel` | recompute (now downwards); flag cancelled shop-floor log rows |

`before_cancel` exists because ERPNext *clears* `batch_no` and
`serial_and_batch_bundle` from the item rows while cancelling — by the time
`on_cancel` runs there is nothing left to read. Found by a failing test.

Manufacturing rules run *before* the generic provisional guard, so the operator gets
the specific message ("batch not reserved for this Work Order") rather than the
generic one.

Produced quantity is summed from **two storage shapes**, because v15 uses either the
legacy `Stock Ledger Entry.batch_no` column or a `Serial and Batch Bundle` — a
Manufacture entry produces the latter, where `sle.batch_no` is NULL. Reading only
one shape reports zero production, which is exactly how this was found.

### `label.py` + `setup/print_formats.py` — the deliverable

`get_batch_label_context()` returns everything the label prints and is used by *both*
the Jinja print format and the React app, so a label printed from the Desk and one
printed from a tablet cannot disagree.

QR codes are generated as **inline SVG** (`qrcode` with `SvgPathImage`): no image
library needed, sharp at any label size, and vector in the PDF. A missing `qrcode`
dependency degrades to a readable text box rather than blocking a production label.

Print format: 100×60 mm thermal label with item code, item name, batch, mfg date,
expiry date, quantity, work order, company and the QR.

### `Batch Ops Settings` — enforcement is configuration

`enforce_batch_assignment`, `auto_fill_batch`, `block_provisional_batch`,
`enforce_company_isolation`, `realtime_enabled`.

`get_setting()` reads `tabSingles` directly and falls back to the *field's declared
default*. `frappe.db.get_single_value` casts a never-saved Single to `0`, which would
silently disable every safety switch on a fresh site — the wrong failure direction,
and a real bug that a test caught.

---

## 3. Module: Shopfloor — section 2

### `api.py` — ten endpoints, no reimplementation

| Endpoint | Standard ERPNext it drives |
|---|---|
| `get_work_orders`, `get_work_order` | `frappe.get_list` (permission-aware), `Bin`, `Work Order Item` |
| `start_production` | `make_stock_entry(..., "Material Transfer for Manufacture")` |
| `record_production` | `make_stock_entry(..., "Manufacture")` + `process_loss_qty` |
| `complete_production` | reads ERPNext's own status; stamps `actual_end_date` |
| `get_session_context` | session, roles, companies, CSRF token, realtime plan |

**Rejected quantity uses ERPNext's own process-loss mechanism.** Run 400, reject 20:
`fg_completed_qty = 400`, `process_loss_qty = 20`, so ERPNext itself reduces the
finished-goods row to 380. Raw material is consumed for all 400, `Work Order.
process_loss_qty` becomes 20, and yield reporting and costing stay correct. No
invented "rejection" concept.

`complete_production` deliberately **cannot** force a Work Order complete — it reads
the real status and refuses while quantity is pending. A shop-floor button must not
be able to declare a half-finished run done.

Material availability resolves the warehouse as `row.source_warehouse →
Work Order.source_warehouse → wip_warehouse`. Reading only the row-level field
reports a phantom shortage, because the WIP warehouse legitimately holds nothing
until material is transferred into it (another test find).

### `Shop Floor Production Entry` — the audit log ERPNext has nowhere for

Operator, attempted/accepted/rejected quantities, rejection reason (a master, not
free text, so yield reports can group by it), remarks, and the linked Stock Entry.
When that Stock Entry is cancelled the row is **flagged, not deleted** — the attempt
happened.

### `realtime.py` — push, with a strict contract

Only rooms the socket server polices are used:

| Room | Carries | For |
|---|---|---|
| `doc:Work Order/<name>` | full progress payload | the Work Order screen |
| `doctype:Work Order` | a content-free "something changed" nudge | list screens |

A hand-rolled company room would be either unjoinable or unchecked — the socket
server only accepts subscriptions it can permission-check (`can_subscribe_doc`,
`can_subscribe_doctype`). The nudge carries no company, quantity or item data
because every user with read access to Work Order receives it.

`after_commit=True` on every publish: an event must not be announced before the
transaction that caused it is durable.

`get_socketio_url()` computes where the client should connect — the socket lives on
its own port in development and behind the same origin under nginx. The **namespace
is the site name**; Frappe runs one socket process for every site on the bench and
the default `/` namespace fails authentication outright. Both facts cost debugging
time and are now documented in code.

### `shopfloor-ui/` — the standalone client

```
src/lib/api.ts        the complete network surface: 12 calls, fetch only
src/lib/realtime.ts   socket lifecycle, re-subscribe on reconnect
src/lib/types.ts      the server's shapes, typed
src/components/       Login, WorkOrderList, WorkOrderScreen, MaterialPanel,
                      BatchPanel, ProductionForm, LabelDialog
```

No Frappe JavaScript, no `frappe.call`, no Desk page. Cookie session plus
`X-Frappe-CSRF-Token` on every write — Frappe only *enforces* the token when the
session already carries one, which happens as soon as the same browser opens the
Desk, so a client that skipped it would work in testing and fail for one user.

**Realtime events are hints, never data.** Every handler re-fetches through REST, so
a dropped packet costs a repaint rather than correctness. The `max` attributes on the
quantity inputs are courtesy hints; the browser test strips one and asserts the
server still refuses. See [architecture.md](architecture.md).

---

## 4. Module: Asset Ops — sections 5 & 6

### The scenario

Asset 1,000,000, two years depreciated to 800,000. A 40,000 freight bill arrives on
its own Purchase Invoice and is booked to a freight *expense* account. The P&L
carries an expense that belongs in the balance sheet, and every remaining
depreciation charge is too low.

### Why this wraps `Asset Value Adjustment`

AVA already does the hard part: it books `Dr Fixed Asset / Cr difference_account` and
calls ERPNext's own `make_new_active_asset_depr_schedules_and_cancel_current_ones`
to revise the *remaining* schedule — finance books, salvage value, leap years,
mid-period proration, already-booked periods. Reimplementing that means
reimplementing depreciation.

ERPNext's similarly-named `Asset Capitalization` is a false friend: it composes a
*new* asset from stock/service/asset items. Wrong tool for retro-fitting a cost onto
an asset that already exists and has been depreciating.

### `Asset Cost Capitalization` — the policy layer

What it adds on top of AVA:

1. **Which invoice row the money came from**, and that it can only be used once.
   `already_capitalized` / `remaining_amount` are computed per invoice *row*, so
   partial capitalization works (25,000 now, 15,000 later, then nothing).
2. **The credit must land on the account that was actually debited** — crediting
   anywhere else leaves the original expense in the P&L. Refused with an explanation.
3. **The role gate** (below).
4. **An immutable audit trail** (below).

Verified numbers from the test suite:

| | Before | After |
|---|---|---|
| Asset value | 800,000 | 840,000 |
| Remaining periods | 8 | 8 (unchanged) |
| Depreciation per period | 100,000 | 105,000 |
| Already-booked periods | untouched | untouched |
| Journal entry | — | Dr Plants and Machineries 40,000 / Cr Freight and Forwarding 40,000 |

### Reversal by counter-adjustment, not by cancelling

Cancelling the AVA makes ERPNext rebuild the schedule with
`value_after_depreciation=None`; on an asset carrying *opening* accumulated
depreciation — precisely our scenario — that path produces an **empty schedule**,
zeroes the finance-book value and flips the asset to "Fully Depreciated". Verified on
erpnext 15.119.0.

So a reversal posts an opposite AVA instead: it goes through AVA's *submit* path with
an explicit new value, which restores 800,000 and rebuilds the 8×100,000 schedule
exactly. It is also the reversal auditors prefer — the mistake and its correction
both stay on the record. Both facts are in the code comment and in
[known-limitations.md](known-limitations.md).

### The role gate

```python
def require_asset_manager():
	if CAPITALIZATION_ROLE in frappe.get_roles():
		return
	frappe.throw(
		_("Only a user with the {0} role may capitalize …"), frappe.PermissionError, title=_("Not Permitted")
	)
```

* Applied in the document's `validate` **and** at the top of every whitelisted
  method. The API guard refuses cleanly before any work; the document guard means no
  other code path can slip past it.
* `frappe.only_for` is deliberately not used: it raises `PermissionError` with an
  *empty message*, so a REST caller gets a bare 403 with nothing to act on. The
  requirement asks for a clear message.
* **ERPNext v15 has no `Asset Manager` role.** The app creates it
  ([setup/roles.py](../setup/roles.py)); without that the restriction would match
  nobody and only look enforced.

Tested from the angle that matters: a signed-in Accounts User calling the endpoint
directly gets `PermissionError`, and so does the same user trying to insert the
DocType by hand.

### `Asset Capitalization Audit Log`

Read-only for everyone, including the Asset Manager who creates the entries — an
audit log its own actors can edit is not an audit log. One row per capitalization
*and* per reversal, recording who (from the session, never from an argument), when,
the amount, the invoice row, the expense account, asset value before/after, the
journal entry, and a JSON snapshot of the depreciation schedule on both sides.

---

## 5. Module: HR Ops — sections 3 & 4

### `api.py::get_hr_dashboard` — section 3

One call returns every required number, grouped: employee, attendance, leave, PMS,
financial, boarding. One call rather than a dozen because a dashboard that loads in
twelve requests shows twelve different moments in time.

Two correctness details:

* **Every read is permission-aware.** `frappe.db.count` and `frappe.get_all` both
  ignore permissions — using either would report the whole site's numbers to a
  company-scoped user. Everything goes through `get_list`. A test asserts a Moonlight
  HR user cannot see Sunrise headcount, and it would have quietly passed with
  `get_all`.
* **A doctype the user may not read counts as zero**, not as an exception — an HR
  Manager has no reason to hold `Loan` permissions, and one optional module must not
  take the whole dashboard down.

Field realities discovered while building it: `late` is a *flag* (`late_entry`) on
Attendance, not a status; `Appraisal` in hrms 15 has **no `status` field** — it is
submittable, so draft = in progress, submitted = complete, and overdue = still draft
after its window closed.

### `setup/hr_workspace.py` — the workspace

`HR Central`: a Custom HTML Block of tiles driven by `get_hr_dashboard`, plus
shortcuts and four link cards covering the whole lifecycle. Three non-obvious
mechanics, all found by making it actually render:

1. `Custom HTML Block` is named **by prompt** — the name travels as `__newname`; a
   plain `name` key is ignored and the row gets a hash.
2. The block must be registered in the workspace's own `custom_blocks` child table
   **and** referenced from the content layout, and Frappe matches the two by
   **label**, not by name.
3. The block's script runs inside a **shadow DOM** with `root_element` in scope —
   `document.querySelector` finds nothing there.

### Onboarding — section 4, data-driven

`Onboarding Checklist Template` keyed on **Department + Designation**, with three
child tables: documents (mandatory?), assets (qty, responsible role) and tasks
(role/user, begin day, duration, **escalate-after days**, blocks-employee-creation).

Why it exists: hrms's own template keys off *Designation* (and Grade) only. A Senior
Accountant in Finance needs Tally access and a salary-account form; the same
designation in Projects needs site-visit insurance. With designation-only templates
that is either one bloated checklist or code branching on department — which the
requirement explicitly forbids.

`template.py::pick_template` ranks matches: explicit **priority** → **specificity**
(department+designation > designation > department > catch-all) → company-specific
over company-agnostic. Shared with offboarding, so both halves of the lifecycle
behave identically.

`events/employee_onboarding.py`:

* `validate` expands the matching template into the standard `activities` table plus
  our documents/assets tables — **only when they are empty**, so a hand edit survives
  a re-save. A template is a starting point, not a straitjacket.
* `on_submit` stamps each Task hrms created with its SLA and a back-reference. The
  SLA lives on the template row but the escalation job works from Tasks, so the
  number has to travel with the Task. This cannot happen earlier: the Tasks do not
  exist until hrms creates them.

hrms keeps doing everything else — Project, Tasks, assignments, status roll-up, and
the standard gate that blocks employee creation until the flagged activities are done
(asserted by a test).

### SLA escalation — section 4, escalated

```
Task ──assigned via ToDo──▶ User ──Employee.user_id──▶ Employee
                                                          │  reports_to
                                                          ▼
                                                       Manager ──▶ user_id
```

Daily scheduled job. A task escalates when `today ≥ exp_end_date + escalate_after`
(the template's number, or the settings default). It notifies the assignee's manager
with a Notification Log plus an email, records `custom_escalated_on` /
`custom_escalated_to`, and adds a comment on the Task.

Details that make it usable rather than annoying: it escalates **once**, then again
only after `re_escalate_after_days`; a completed task never escalates; a task inside
its grace period is left alone; and if no manager can be found the HR Managers are
notified instead, so an escalation never vanishes silently. All six behaviours have
tests, using an `as_on` parameter to time-travel instead of waiting days.

### Offboarding — section 4

`Employee Offboarding` (submittable) owns what ERPNext has nowhere to keep:
resignation and last working dates, notice period, the **clearance matrix**, assets
to recover, and live loan/advance/expense-claim/leave figures. It creates and tracks
the standard `Employee Separation`, which keeps owning the activity/task side.

On submit: clearances come from the matching `Offboarding Clearance Template`, assets
are pulled from ERPNext's own `Asset.custodian` field, and dues are computed.

**The gate.** `complete_offboarding()` refreshes dues, then collects *all* blockers
and refuses with the whole list — HR sees the remaining picture instead of
discovering it one item per attempt:

* mandatory clearance pending (optional areas do not block)
* company property not returned
* employee loan or advance outstanding
* exit interview missing (off by default)

Only when the list is empty does it set `Employee.status = "Left"` and
`relieving_date`. Every rule is a switch in `HR Ops Settings`.

Two Frappe mechanics that shaped the implementation, both found by tests:

* Clearances are ticked *during* the notice period — i.e. after submit — so those
  fields need `allow_on_submit` on both the child fields and the parent's table field.
* `validate` does **not** run on an update-after-submit, and anything set in
  `on_update_after_submit` happens after the row is written. Signature stamping
  therefore lives in `before_update_after_submit`.

Dues are read live from the source documents (`Loan` from the optional lending app,
`Employee Advance`, `Expense Claim`, leave allocations) rather than stored once, so a
settlement made after the record was created is reflected. A missing lending app is
not an error — it means there are no loans.

---

## 6. Cross-cutting: company isolation — section 6

Three layers, because any one of them alone is insufficient:

| Layer | Mechanism | Stops |
|---|---|---|
| Reads, lists | `permission_query_conditions` on Batch, Production Batch Assignment, Asset Cost Capitalization, Asset Capitalization Audit Log, Employee Offboarding | list views, reports, link searches, `/api/resource` |
| Reads, one document | `has_permission` on Batch | fetching a known name directly |
| Writes | document `validate` on Stock Entry, Delivery Note, Sales Invoice, Purchase Receipt, Purchase Invoice, Stock Reconciliation | using a batch you cannot see |

The write layer is the decisive one: hiding a field stops nobody with a terminal.
The batch guard inspects **both** v15 storage shapes (legacy `batch_no` and Serial
and Batch Bundle), otherwise it is bypassed by switching input style — which a test
asserts.

`Batch` has no company field in ERPNext at all, because a batch hangs off an Item
and companies are separated by warehouse. That works while batches are a by-product
of a stock movement; it does not work for a batch reserved *before* any movement, so
`custom_company` is added and populated from the Work Order — never from the session.

Tests use `frappe.get_list` (not `get_all`) as a real signed-in user of the other
company, because `get_all` ignores permissions and would report a false pass.

---

## 7. Setup and install

Everything is code, run from `after_install` **and** `after_migrate`, all idempotent:

| Function | Creates |
|---|---|
| `setup/roles.py` | the `Asset Manager` role |
| `setup/custom_fields.py` | Batch traceability fields, Employee Onboarding checklist tables, Task SLA fields, and the compatibility shim |
| `setup/permissions.py` | read-only `Batch` access for Manufacturing/Stock roles — standard ERPNext grants it only to Item Manager, so operators could not see the numbers they must print |
| `setup/print_formats.py` | the Batch Label |
| `setup/hr_workspace.py` | HR Central + its dashboard block |
| `install.py` | default numbering rule, rejection reasons, both settings singletons |

Sample data is separate and explicit (three commands), so installing the app never
writes demo records into a real site:

* `setup/demo_data.py` — two companies, juice item with 180-day shelf life, four raw
  materials, opening stock, BOM + 1000-unit Work Order per company, four users with
  company-scoped User Permissions
* `setup/asset_demo.py` — fiscal years, asset category, the 1,000,000 asset two
  years depreciated, the 40,000 freight invoice, Asset Manager and non-Asset-Manager
  users
* `setup/hr_demo.py` — holiday list, departments, designations, employees wired into
  a reporting line, three onboarding templates, one clearance template

`asset_demo` and `hr_demo` also expose factories (`make_asset`,
`make_freight_invoice`, `make_onboarding`, `make_employee_for_offboarding`) used by
the tests — see [testing.md](testing.md) for why per-test fixtures are mandatory here.

---

## 8. Patterns used throughout

**Orchestrate, never reimplement.** Stock movements come from ERPNext's
`make_stock_entry`; asset revaluation from `Asset Value Adjustment`; boarding tasks
from hrms's boarding controller. Our code decides *policy* and lets ERPNext do the
posting.

**The server is the authority.** Every rule lives in `validate` or a whitelisted
method, never only in the UI. Tests attack through the API as real users rather than
clicking a hidden button.

**Enforcement is configuration.** `Batch Ops Settings` and `HR Ops Settings` hold
every switch; nothing is a constant in the code. `get_setting()` falls back to the
field's declared default so a fresh site fails *safe*.

**Read the live source, do not cache derived truth.** Produced quantity comes from
the stock ledger, dues from the loan/advance documents, asset value from ERPNext's
own helper. Where a value is stored (expiry, batch state), it is read back from the
document that owns it.

**History is flagged, never deleted.** Cancelled batches are disabled, cancelled
production log rows are marked, reversals are posted as counter-entries, audit logs
are read-only.

**Errors say what to do next.** "Work Order X has only 250 Nos left to assign (750 of
1000 already reserved). Reduce Batch Quantity to 250 or less." — not "validation
failed".
