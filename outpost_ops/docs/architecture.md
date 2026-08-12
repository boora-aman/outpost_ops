# Frontend/backend split — the dual-backend pattern

> Requirement: *"Build this interface as a standalone React or Vue application,
> separate from the Frappe Desk, talking to ERPNext purely via REST APIs — not a
> Frappe Desk page."* and *"Document your frontend/backend split and how it mirrors
> the 'dual-backend architecture' pattern you've described from your production
> work."*

## The shape

```
┌────────────────────────────────────────────────────────┐
│  React shop-floor client   (shopfloor-ui/)             │
│  Vite · TypeScript · socket.io-client                  │
│                                                        │
│  Stateless view layer. Owns no truth. Loads no Frappe  │
│  JavaScript. Hosted as a plain static bundle.          │
└───────────┬──────────────────────────┬─────────────────┘
            │                          │
   HTTPS    │ request / reply          │ WebSocket
   (REST)   │ every write, every read  │ server-initiated push only
            ▼                          ▼
┌────────────────────────┐   ┌──────────────────────────────┐
│ Frappe / Python  :8007 │   │ Node socket.io        :9007  │
│                        │   │                              │
│ SYSTEM OF RECORD       │   │ TRANSPORT ONLY               │
│  · authentication      │◀──┤  · carries no truth          │
│  · permissions         │   │  · never writes to the DB    │
│  · validation          │   │  · fed by Redis pub/sub      │
│  · transactions, locks │   │  · rooms are permission-     │
│  · stock ledger + GL   │   │    checked on subscribe      │
└───────────┬────────────┘   └──────────────────────────────┘
            │
            ▼
      MariaDB — the only truth
```

Two backends, one authority. The Python process owns every decision; the Node
process is a loudspeaker. That asymmetry is the whole pattern — the same one
behind the Digital Concierge system on my CV, where segment-based itineraries had
to appear on several screens at once without any screen becoming a second source
of truth.

## What lives where

| Concern | Where | Why there |
|---|---|---|
| Who the user is | Frappe session (`sid` cookie) | The client must not be able to assert its own identity |
| What they may do | `frappe.has_permission`, `check_permission`, query conditions | The UI hides buttons for comfort; the server refuses regardless |
| Batch numbering, quantity limits | Python, under row locks | Correctness needs one serialisation point (see `concurrency.md`) |
| Stock and accounting | ERPNext's own Stock Entry / GL code | Never reimplemented, only orchestrated |
| Screen state | React | Cheap to rebuild, so it can be thrown away and re-fetched |
| "Something changed" | socket.io | The one thing HTTP request/reply cannot do |

## The client is genuinely decoupled

* No Frappe JS bundle, no `frappe.call`, no Desk page, no jQuery. Only `fetch` and
  `socket.io-client`.
* Every server interaction is a whitelisted method under `/api/method/…`
  (`shopfloor-ui/src/lib/api.ts` is the complete inventory — 12 calls).
* It can be hosted anywhere. Built output goes to `outpost_ops/public/shopfloor`
  purely for reviewer convenience; put it on a CDN and only the base URL changes.
* Dev runs on its own Vite server on port 5173, with REST proxied to the bench so
  the session cookie stays same-origin.

## Realtime, and the rule that keeps it honest

**An event is a hint, never data.**

```
operator B records production
        │
        ├─ Python commits the Stock Entry  ← truth changes here, and only here
        │
        └─ after_commit → publish_realtime
                 │
                 ▼
        operator A's tablet hears "WO-00123 changed"
                 │
                 └─ re-fetches GET get_work_order  ← permissions re-applied
                          │
                          └─ repaints
```

Three consequences worth stating plainly:

1. **A dropped packet costs a repaint, not correctness.** Tablets sleep, wifi dies
   in a warehouse, browsers background themselves. A UI that treated socket
   messages as the data would drift silently the first time one went missing. Here
   the reconnect handler simply re-fetches everything.
2. **`after_commit=True` is mandatory.** Announcing before the transaction is
   durable invites the client to re-fetch and read the *old* state — a race the
   user would report as "it showed the wrong number for a second".
3. **Rooms are asked for, never invented.** Frappe's socket server only lets a
   client join rooms it polices — `doc_subscribe` re-checks permission on that
   document, `doctype_subscribe` re-checks read access. So the socket cannot become
   a way around the company isolation the REST layer enforces. The full-payload
   event goes to the *document* room; list screens get a content-free nudge on the
   doctype room and re-fetch through the filtered API.

Two implementation details that are easy to get wrong, both learned here the hard
way (see `known-limitations.md`):

* The socket.io **namespace must be the site name** (`/test.local`). Frappe runs
  one Node process for every site on the bench and separates them by namespace;
  the default `/` namespace fails authentication outright.
* In development the socket lives on a **different port** (9007) from the web
  server (8007). That is cross-origin, and it works because Frappe's socket server
  sets `origin: true, credentials: true` and its auth middleware compares only the
  *hostname*. Behind nginx, `/socket.io` is proxied on the same origin. The server
  computes which case applies and tells the client
  (`shopfloor.realtime.get_socketio_url`) instead of the client guessing.

## Authentication and CSRF

Cookie session, deliberately — a shop-floor tablet with a long-lived API secret in
`localStorage` is a worse trade than a session cookie.

* Login posts to `/api/method/login`; the browser keeps `sid`.
* Every write carries `X-Frappe-CSRF-Token`, fetched in the bootstrap call.
  Frappe only *enforces* the token when the session already carries one — which
  happens as soon as the same browser also opens the Desk. A client that skipped it
  would work in testing and fail for the one user who had ERPNext open in another
  tab. Verified in both directions: with the header the write succeeds, without it
  the server answers `CSRFTokenError`.
* No CORS configuration is needed anywhere: dev is same-origin through the Vite
  proxy, production is same-origin by construction.

## Where the boundary is drawn, in code

```
outpost_ops/shopfloor/api.py       ← the only server surface (10 endpoints)
outpost_ops/shopfloor/realtime.py  ← publisher + subscription plan
outpost_ops/batch_ops/api.py       ← batch reservation (retry-wrapped)
outpost_ops/batch_ops/label.py     ← label data shared by app and print format

shopfloor-ui/src/lib/api.ts        ← the only client-side network code
shopfloor-ui/src/lib/realtime.ts   ← socket lifecycle, re-subscribe on reconnect
shopfloor-ui/src/components/*      ← views; no business rules
```

The label is a good example of the split done right: `get_batch_label_context`
feeds both the React preview and the Jinja print format, so a label printed from a
tablet and one printed from the Desk cannot disagree — the same fact rendered
twice, not computed twice.

## What the client deliberately does *not* do

* It does not decide whether a quantity is allowed. Its `max` attributes are
  courtesy hints that go stale the moment another operator produces; the browser
  test `shows the server's refusal instead of trusting its own limits` strips them
  and asserts the server still refuses.
* It does not build Stock Entries. It asks for production to be recorded, and
  Python builds the standard document.
* It does not filter by company. It asks for work orders and receives whatever the
  server's query conditions allow.
