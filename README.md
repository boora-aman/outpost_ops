# Outpost Ops

Advanced ERPNext v15 customizations, built for the Outpost Work LLP assignment.

| | |
|---|---|
| **Frappe / ERPNext / HRMS / Lending** | 15.117.0 / 15.119.0 / 15.63.2 / version-15 |
| **Python** | 3.14 |
| **Automated tests** | **131 server tests** (FrappeTestCase) + **6 browser tests** (Playwright) — all passing |
| **Modules** | Batch Ops · Shopfloor · HR Ops · Asset Ops |

Everything here is a layer *on top of* ERPNext. Every stock movement is a standard
Stock Entry, every posting a standard Journal Entry, every onboarding task a standard
Task. Nothing standard was forked or replaced.

---

## What was asked, and where it lives

| # | Requirement | Implementation | Tests |
|---|---|---|---|
| 1 | Batch assignment before FG manufacture | [batch_ops/](outpost_ops/batch_ops/) | `test_batch_assignment.py`, `test_batch_label.py` |
| 1 ⚡ | Two users, same second, no duplicates or over-allocation | [batch_ops/batch_number.py](outpost_ops/batch_ops/batch_number.py), [utils/concurrency.py](outpost_ops/utils/concurrency.py) | `test_batch_concurrency.py` |
| 2 | Simplified manufacturing flow | [shopfloor/api.py](outpost_ops/shopfloor/api.py) | `test_shopfloor_api.py` |
| 2 ⚡ | Standalone React app, REST only | [shopfloor-ui/](../shopfloor-ui/) | `e2e/shopfloor.spec.ts` |
| 2 ⚡ | Realtime, no manual refresh | [shopfloor/realtime.py](outpost_ops/shopfloor/realtime.py) | `test_realtime.py` + browser test |
| 2 ⚡ | Document the dual-backend split | [docs/architecture.md](outpost_ops/docs/architecture.md) | — |
| 3 | Centralized HRMS workspace + dashboard | [hr_ops/api.py](outpost_ops/hr_ops/api.py), [setup/hr_workspace.py](outpost_ops/setup/hr_workspace.py) | `test_hr_dashboard.py` |
| 4 | Onboarding / offboarding | [hr_ops/](outpost_ops/hr_ops/) | `test_hr_onboarding.py`, `test_hr_offboarding.py` |
| 4 ⚡ | Checklist data-driven per Department + Designation | [hr_ops/template.py](outpost_ops/hr_ops/template.py) | `test_hr_onboarding.py` |
| 4 ⚡ | SLA escalation to the task owner's manager | [hr_ops/escalation.py](outpost_ops/hr_ops/escalation.py) | `test_hr_onboarding.py` |
| 5 | Asset cost capitalization | [asset_ops/](outpost_ops/asset_ops/) | `test_asset_capitalization.py` |
| 5 ⚡ | Asset Manager only, blocked via direct API | [asset_ops/…/asset_cost_capitalization.py](outpost_ops/asset_ops/doctype/asset_cost_capitalization/asset_cost_capitalization.py) | `test_asset_capitalization.py` |
| 5 ⚡ | Audit log of every capitalization and reversal | [asset_ops/doctype/asset_capitalization_audit_log/](outpost_ops/asset_ops/doctype/asset_capitalization_audit_log/) | `test_asset_capitalization.py` |
| 6 ⚡ | Multi-company isolation (batches + assets) | [utils/permissions.py](outpost_ops/utils/permissions.py) | `test_company_isolation.py`, `test_asset_company_isolation.py` |
| 7 | Scaling note | [docs/scaling.md](outpost_ops/docs/scaling.md) | — |

⚡ = escalated requirement.

**Full walkthrough of the code and the reasoning:** [docs/implementation.md](outpost_ops/docs/implementation.md).

---

## Install

```bash
# 1. apps (lending is required for Employee Loan figures)
bench get-app https://github.com/frappe/erpnext --branch version-15
bench get-app https://github.com/frappe/hrms   --branch version-15
bench get-app https://github.com/frappe/lending --branch version-15
bench get-app /path/to/outpost_ops

# 2. site
bench new-site outpost.local
bench --site outpost.local install-app erpnext hrms lending outpost_ops

# 3. sample data (three commands, all idempotent)
bench --site outpost.local execute outpost_ops.setup.demo_data.setup_all
bench --site outpost.local execute outpost_ops.setup.asset_demo.setup_asset_demo
bench --site outpost.local execute outpost_ops.setup.hr_demo.setup_hr_demo
```

`install-app` does the rest by itself — custom fields, the `Asset Manager` role,
role permissions, both settings singletons, the default batch numbering rule, the
batch label print format, rejection reasons and the HR Central workspace. There is
no "now import these fixtures" step.

### Shop-floor app

```bash
cd apps/outpost_ops/shopfloor-ui
yarn install
yarn dev     # http://localhost:5173, REST proxied to the bench
yarn build   # emits to outpost_ops/public/shopfloor -> /assets/outpost_ops/shopfloor/
```

Environment variables (all optional): `SHOPFLOOR_API_URL`, `SHOPFLOOR_URL`,
`SHOPFLOOR_PASSWORD`. Deliberately *not* named `FRAPPE_URL` — that name is commonly
already exported in a Frappe developer's shell, pointing at a different bench.

---

## Run the tests

```bash
bench --site outpost.local set-config allow_tests true
bench --site outpost.local run-tests --app outpost_ops          # 131 server tests

cd apps/outpost_ops/shopfloor-ui
yarn build && yarn e2e                                          # 6 browser tests
```

The browser suite needs the bench running (`bench start`) and the sample data
loaded. It runs against the built bundle served by Frappe, so no dev server is
required.

---

## Demo logins

Password for every demo user: `OutpostOps@2026`

| User | Role | What they demonstrate |
|---|---|---|
| `operator1@sunrise.test` | Manufacturing User | Shop floor, Sunrise Foods only |
| `operator2@sunrise.test` | Manufacturing User | The second operator in the realtime test |
| `operator@moonlight.test` | Manufacturing User | Company isolation — cannot see Sunrise data |
| `prod.manager@sunrise.test` | Manufacturing + Stock Manager | Full manufacturing access |
| `asset.manager@outpost.test` | **Asset Manager** | May capitalize costs |
| `accounts.user@outpost.test` | Accounts User | Must be *refused* capitalization |
| `hr.manager@sunrise.test` | HR Manager | HR Central workspace |
| `it.head@sunrise.test` | HR User | Receives SLA escalations (Sanjay reports to him) |
| `it.exec@sunrise.test` | HR User | The assignee whose overdue task escalates |

---

## Screenshots

| | |
|---|---|
| [Shop-floor work orders](outpost_ops/docs/screenshots/02-work-orders.png) | [Work order detail](outpost_ops/docs/screenshots/03-work-order.png) |
| [Batch label with QR](outpost_ops/docs/screenshots/04-batch-label.png) | [HR Central](outpost_ops/docs/screenshots/05-hr-central.png) |

---

## Documentation

| Document | What it covers |
|---|---|
| [docs/implementation.md](outpost_ops/docs/implementation.md) | Every module, file by file: what it does, why it is built that way |
| [docs/concurrency.md](outpost_ops/docs/concurrency.md) | The locking mechanism, and the proof — required by section 1 |
| [docs/architecture.md](outpost_ops/docs/architecture.md) | Frontend/backend split, dual-backend pattern — required by section 2 |
| [docs/scaling.md](outpost_ops/docs/scaling.md) | Scaling to multi-location, high-user-volume — required by section 7 |
| [docs/known-limitations.md](outpost_ops/docs/known-limitations.md) | What is not done, what is worked around, and the upstream bugs found |
| [docs/testing.md](outpost_ops/docs/testing.md) | Every test, what it proves, and how to run it |

---

## Things worth knowing before reviewing

Five findings from building this, each documented where it matters:

1. **MariaDB aborts a hot-row `SELECT ... FOR UPDATE`** under REPEATABLE READ
   (error 1020 on `tabSeries`, the row every naming-series document in Frappe
   shares). Row locking alone is *not* sufficient on MariaDB — a bounded retry with
   full jitter is load-bearing. → [concurrency.md](outpost_ops/docs/concurrency.md)
2. **`Batch` has no company field** in ERPNext; company separation happens at the
   warehouse level, which does not exist yet for a batch reserved before production.
   → [custom_fields.py](outpost_ops/setup/custom_fields.py)
3. **ERPNext v15 has no `Asset Manager` role** — the app creates it, otherwise the
   restriction would match nobody and only *look* enforced.
   → [setup/roles.py](outpost_ops/setup/roles.py)
4. **Cancelling an `Asset Value Adjustment` corrupts the depreciation schedule** on
   an asset with opening accumulated depreciation (empty schedule, "Fully
   Depreciated"). Reversal is posted as a counter-adjustment instead.
   → [known-limitations.md](outpost_ops/docs/known-limitations.md)
5. **erpnext 15.119 is newer than frappe 15.117/15.118** on this bench and queries a
   `Contact` field that does not exist, breaking any Purchase Invoice for a party
   with contacts. A documented compatibility shim keeps the bench working; the real
   fix is aligning versions. → [known-limitations.md](outpost_ops/docs/known-limitations.md)

---

## Licence

MIT
