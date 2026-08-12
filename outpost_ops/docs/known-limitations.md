# Known limitations, workarounds and upstream findings

Written plainly, because a reviewer finding these unmentioned is worse than reading
about them here.

---

## Upstream bugs and version issues found while building

### 1. erpnext 15.119 is newer than frappe version-15 and queries a field that does not exist

`erpnext/accounts/party.py::get_party_contact` filters on
`Contact.is_billing_contact`. That field is **absent from frappe version-15**
(checked to 15.118.0, and absent from `contact.json`). The result is a hard SQL error
— `Unknown column 'tabContact.is_billing_contact'` — on **any Purchase or Sales
Invoice for a party that has contacts**. It surfaced here while creating the freight
invoice for the asset scenario.

**Workaround shipped:** the field is added as a Custom Field
([setup/custom_fields.py](../setup/custom_fields.py), `COMPAT_FIELDS`), which
restores the column with a harmless default of 0. The shim removes itself the day
frappe ships the field, because `create_custom_fields` skips a fieldname that already
exists as a standard field.

**Proper fix:** align the app versions — either upgrade frappe to a release that has
the field, or pin erpnext to 15.118. This is a bench-level decision, not an app-level
one.

### 2. Cancelling an Asset Value Adjustment corrupts the depreciation schedule

On an asset carrying **opening accumulated depreciation** (an existing asset — the
exact scenario in the assignment), cancelling an AVA leaves:

* an **empty** active depreciation schedule (0 rows),
* the finance-book `value_after_depreciation` at **0**,
* the asset status flipped to **"Fully Depreciated"**.

Cause: the cancel path calls
`make_new_active_asset_depr_schedules_and_cancel_current_ones(..., value_after_depreciation=None, ...)`.
The submit path, which passes an explicit value, behaves correctly.

**Workaround shipped:** a reversal posts an opposite AVA (a counter-adjustment)
instead of cancelling the original. Verified to restore 800,000 and the 8×100,000
schedule exactly. It is also the reversal auditors prefer — both entries stay on the
record. The original AVA is therefore left submitted by design.

### 3. MariaDB aborts locking reads on hot rows under REPEATABLE READ

`(1020, "Record has changed since last read in table 'tabSeries'")`. Not an app bug
and not specific to our schema: `tabSeries` is the single row Frappe increments to
name *any* naming-series document. Row locking alone is therefore insufficient on
MariaDB; the bounded retry with full jitter in
[utils/concurrency.py](../utils/concurrency.py) is load-bearing, not decorative. Full
discussion in [concurrency.md](concurrency.md).

### 4. Standard ERPNext gaps this app fills (not bugs, but worth knowing)

| Gap | Consequence | What we did |
|---|---|---|
| `Batch` has no `company` field | No way to scope a batch to a company before it has stock | Added `custom_company` + a three-layer isolation rule |
| `Batch` read permission is granted only to *Item Manager* | Shop-floor operators cannot see the batch numbers they must print | Read-only Custom DocPerms for Manufacturing/Stock roles |
| **No `Asset Manager` role exists in v15** | A restriction on that role would match nobody and only *look* enforced | The app creates the role on install |
| hrms onboarding templates key off Designation (and Grade) only | Same designation in two departments cannot have different checklists | Department + Designation templates |
| hrms has no SLA or escalation on boarding tasks | An overdue task sits there until someone notices | Daily escalation to the assignee's manager |
| hrms gates *employee creation* but nothing on separation | Nothing prevents releasing an employee who holds a laptop and owes money | The clearance gate in `Employee Offboarding` |
| Manager roles are additive | A user with only *Manufacturing Manager* cannot read a Work Order | Demo users carry both Manager and User roles |
| An Employee with a `user_id` gets a self-restricting User Permission | An HR Manager who is also an employee sees exactly one employee, so the dashboard reads "1" | `hr_demo.relax_hr_self_permissions()` removes the Employee-level permission for HR staff, keeping the Company one |

---

## Limitations of this implementation

### Batch and manufacturing

* **Provisional batches are hidden by validation, not from every dropdown.** A batch
  reserved before production has zero stock, so ERPNext's own batch selectors (which
  filter on available quantity) already exclude it, and any attempt to use it is
  refused server-side. A plain `Batch` link field on a custom form would still *list*
  it. Closing that everywhere needs a client-side `set_query` per doctype; the
  server-side refusal is the authoritative guard.
* **One batch per Manufacture Stock Entry row.** Producing against three batches in
  one entry means three rows. ERPNext supports multiple batches per row through a
  Serial and Batch Bundle; our auto-fill picks a single batch that covers the row and
  says so explicitly when none does.
* **Batch numbering is per-database.** See [scaling.md](scaling.md) — globally unique
  numbers across sharded sites would need the counter to move to one authority.
* **No Job Card / operations flow.** The demo BOM has no operations. The shop-floor
  API drives Work Orders directly; adding operations would mean surfacing Job Cards,
  which the assignment's simplified flow explicitly does not ask for.

### Shop-floor app

* **No offline mode.** A tablet that loses wifi shows a red "Offline" indicator and
  recovers on reconnect (it re-subscribes and re-fetches), but it cannot queue
  production entries while disconnected. Queuing writes offline needs conflict
  resolution against the same quantity locks — a genuine piece of work, not a flag.
* **Rejected units are recorded as process loss, not moved to a rejection warehouse.**
  Standard, correct for yield and costing, and what ERPNext models. A client wanting
  physical segregation of rejects would need an extra Stock Entry into a Rejected
  warehouse.
* **No push notifications**; realtime only reaches an open browser.

### Asset capitalization

* **One invoice row per document.** Capitalizing three rows means three documents,
  each auditable. A child table would allow one, at the cost of a more complicated
  double-capitalization guard.
* **Only expense-account rows.** A row already marked `is_fixed_asset` is refused —
  its cost is capital already.
* **`Administrator` bypasses the role gate**, because Frappe's Administrator holds
  every role by definition. Every *real* user is checked. Called out because a
  reviewer testing as Administrator will see it succeed.

### HR

* **Leave balance is informational.** It is read from allocations for the settlement
  figure; encashment itself is a payroll action and is not automated.
* **Final settlement amount is entered, not computed.** Computing it means salary
  structures, notice-period recovery and gratuity — a payroll project, not an
  offboarding field.
* **Escalation notifies via Notification Log + email.** No WhatsApp/SMS; the hook
  point is one function (`escalation.notify`) if a client wants it.
* **The escalation job runs daily.** A 1-day SLA therefore escalates on the next run,
  not at the hour it expires. Hourly scheduling is a one-line hook change.

### Testing

* **The server suite writes committed data.** ERPNext commits while posting stock
  ledgers, journal entries and depreciation schedules, so tests that post cannot rely
  on the runner's rollback. They therefore build their own fixtures per test and top
  up raw material — see [testing.md](testing.md). Consequence: running the suite grows
  the site's data. On a throwaway test site that is fine; do not run it against
  production data.
* **The browser suite needs `bench start` and the sample data.** It is not hermetic:
  it drives the real site, which is the point.
* **No load test.** The concurrency suite proves *correctness* under simultaneous
  access with 8 concurrent writers; it does not measure throughput.
