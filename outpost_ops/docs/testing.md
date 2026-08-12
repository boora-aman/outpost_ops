# Testing guide

> Requirement: *"Automated test cases (Frappe's FrappeTestCase) for every
> concurrency- and security-sensitive flow called out above — not just prose test
> descriptions."*

**131 server tests + 6 browser tests. All passing.**

```bash
bench --site <site> set-config allow_tests true
bench --site <site> run-tests --app outpost_ops                      # all 131
bench --site <site> run-tests --module outpost_ops.tests.test_batch_concurrency

cd apps/outpost_ops/shopfloor-ui
yarn build && yarn e2e                                               # 6 browser tests
yarn e2e --grep "without a refresh"                                  # the realtime proof
```

---

## What each file proves

| File | Tests | Proves |
|---|---|---|
| `test_batch_concurrency.py` | 4 | **The escalated concurrency requirement.** Two users, same second, same Work Order |
| `test_batch_assignment.py` | 18 | Batch exists before production; expiry from shelf life; configurable formats; the Manufacture entry uses the reserved batch; every edge case listed in section 1 |
| `test_batch_label.py` | 6 | The label carries all required fields, renders with a QR *before* any production, and respects company isolation |
| `test_shopfloor_api.py` | 16 | The simplified flow end to end, rejection as process loss, and that a shop-floor button cannot declare an unfinished run complete |
| `test_realtime.py` | 8 | Events are published, scoped, after-commit, switchable, and that another company cannot subscribe to the document room |
| `test_company_isolation.py` | 8 | **Section 6, batches.** Invisible in lists, unreadable by name, refused on write, and not bypassable via the bundle input style |
| `test_asset_capitalization.py` | 18 | **Section 5.** The exact 1,000,000 / 40,000 scenario, the role gate via direct API, double-capitalization, reversal, and the audit trail |
| `test_asset_company_isolation.py` | 5 | **Section 6, assets.** Right role, wrong company: refused. Audit entries do not leak |
| `test_hr_onboarding.py` | 19 | **Department + Designation checklists** and **SLA escalation to the owner's manager** |
| `test_hr_offboarding.py` | 21 | **The clearance gate** — nothing releases an employee who holds property or owes money |
| `test_hr_dashboard.py` | 8 | Every required number, and that a dashboard tile cannot leak the other company's headcount |

---

## The concurrency proof, in detail

`test_batch_concurrency.py` is the file the requirement singles out.

Each simulated operator runs in **its own thread with its own database connection**
(`frappe.init` + `frappe.connect` inside the thread), and a `threading.Barrier`
releases them all at the same instant.

> The separate connection is the whole test. Threads sharing one connection share one
> transaction — the race never happens, and the test would pass while proving nothing.

They call the same whitelisted endpoint a tablet calls, so retry behaviour is
exercised too.

| Test | Scenario | Asserted |
|---|---|---|
| `test_over_allocation_is_impossible` | two users, 600 each, WO of 1000 | exactly one succeeds; the loser gets the business message, not a database crash; `Σ reserved = 600 ≤ 1000` |
| `test_no_duplicate_batch_numbers_under_load` | eight users, 100 each | all eight succeed with **eight distinct** batch numbers, all real Batch documents |
| `test_partial_production_split_without_double_assignment` | 400 / 350 / 250 concurrently | sum lands exactly on 1000; a further 1-unit request is refused |
| `test_serials_are_contiguous_after_concurrent_load` | six users at once | the counter advances **exactly six times** — no gap (burned serial), no repeat (failed lock) |

Verified stable across repeated runs, not a single lucky pass.

One subtlety inside the test itself: after the threads commit, the test's own
connection is still in REPEATABLE READ and would keep serving its pre-thread
snapshot. `refresh_snapshot()` ends that transaction before asserting — without it
every assertion reads stale data and the suite reports comfortable nonsense.

---

## The security tests

Every security test attacks through the same route an attacker would — a signed-in
user calling the endpoint — not a hidden button.

| Attack | Test | Result |
|---|---|---|
| Non-Asset-Manager calls the capitalize endpoint | `test_a_user_without_the_role_is_refused_by_the_api` | `PermissionError` naming the required role and the current user |
| …bypasses the API and inserts the DocType | `test_a_user_without_the_role_cannot_build_the_document_either` | `PermissionError` |
| …tries to reverse, or even preview | two tests | `PermissionError` |
| Other company lists a batch | `test_other_company_cannot_list_the_batch` | empty |
| Other company fetches a batch by exact name | `test_other_company_cannot_read_the_batch_by_name` | `has_permission` False |
| Other company uses a known batch in a transaction | `test_other_company_cannot_use_the_batch_in_a_transaction` | refused on validate |
| …switches to the Serial and Batch Bundle input style | `test_isolation_survives_the_bundle_input_style` | refused |
| Other company subscribes to a Work Order's realtime room | `test_another_company_cannot_subscribe_to_the_document_room` | `PermissionError` from Frappe's own gatekeeper |
| Other company reads the audit trail | `test_audit_entries_are_invisible_to_the_other_company` | empty |
| Asset Manager edits the audit log | `test_the_audit_log_cannot_be_edited` | no write, no delete permission |
| Client sends a write with no CSRF token | verified over HTTP with curl | `CSRFTokenError` |

Reads are asserted with `frappe.get_list`, never `frappe.get_all` — `get_all` ignores
permissions and would report a false pass. That distinction is stated in the test
docstrings so nobody "simplifies" it later.

---

## Browser tests (Playwright, Chromium)

`shopfloor-ui/e2e/` — these exist for the requirements that cannot be proven
server-side.

| Test | Proves |
|---|---|
| `signs in and lists work orders with live progress` | the standalone bundle boots, authenticates, and the socket handshake succeeds |
| `reserves a batch before production and shows a printable label` | the label with its QR is available while produced qty is still zero |
| `shows the server's refusal instead of trusting its own limits` | strips the form's `max` (simulating stale client state) and asserts the **server** still refuses |
| **`second operator's production appears without a refresh`** | **the escalated realtime requirement**: two browser contexts, operator B posts through the API, operator A's screen repaints on its own and names who did it |
| `capture the shop-floor screens` | the documentation screenshots |
| `HR Central workspace renders for an HR Manager` | the Desk workspace and its dashboard tiles render for a real non-admin user |

---

## Why these tests build their own fixtures

ERPNext **commits** while posting stock ledgers, journal entries and depreciation
schedules. A test that posts therefore leaves data behind even though
`FrappeTestCase` rolls back at the end. Three consequences, all learned by watching
the suite fail:

1. **Per-test fixtures where the test posts.** `test_asset_capitalization` creates a
   fresh asset *and* a fresh freight invoice in `setUp`, because a capitalized invoice
   row is consumed permanently and tests sharing one asset contaminate each other.
   `test_hr_offboarding` makes a fresh employee per test.
2. **Stock is topped up at class level.** `ensure_test_stock()` receives raw material
   up to a target, because production consumes stock that is not rolled back — without
   it the suite slowly drains its own fixtures and starts failing on "insufficient
   material", a false failure that says nothing about the code. It is called from
   `setUpClass`, **never** inside a test: it commits, and a commit mid-test makes that
   test's half-built data permanent (which is exactly how a leaked numbering rule once
   broke an unrelated assertion).
3. **Assertions are on deltas, not absolutes.** The dashboard tests measure before and
   after; a test that hardcoded "12 employees" would fail for reasons unrelated to the
   code.

Tests that only *read* or only build drafts rely on the normal rollback.

---

## Bugs these tests caught

Every one of these was found by a failing test, not by review:

| Bug | Test that caught it |
|---|---|
| MariaDB aborting locking reads on `tabSeries` under load | `test_no_duplicate_batch_numbers_under_load` |
| Produced quantity read only from the legacy `batch_no` column, so a v15 bundle reported zero | `test_manufacture_uses_the_reserved_batch` |
| ERPNext clearing `batch_no` during cancel, so the assignment never recovered | `test_cancelling_production_returns_the_batch_to_provisional` |
| `on_cancel` assignments to `self.status` never reaching the database | `test_unused_assignment_can_be_cancelled…` |
| `get_single_value` returning `0` for an unsaved Single, disabling every safeguard | `test_manufacture_without_any_reservation_is_blocked` |
| Frappe auto-filling a field named `company`, making an all-company rule unsavable | `test_batch_number_follows_the_configured_format` |
| Material availability read from the WIP warehouse, reporting a phantom shortage | `test_work_order_list_carries_everything_the_screen_shows` |
| Clearance fields not editable after submit | the whole offboarding suite |
| `validate` not running on update-after-submit, so signatures were never stored | `test_marking_a_clearance_records_who_and_when` |
| `Appraisal.status` not existing in hrms 15 | `test_pms_counts_pending_completed_and_overdue` |
| socket.io namespace and port wrong, so realtime never connected | `signs in and lists work orders with live progress` |
| A company-scoped realtime room that no client could ever join | `test_recording_production_publishes_an_event` |
| `FRAPPE_URL` in the developer's shell hijacking the test config | `second operator's production appears without a refresh` |
