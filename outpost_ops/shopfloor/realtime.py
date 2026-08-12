# Copyright (c) 2026, Aman Boora and contributors
# For license information, please see license.txt
"""Realtime production events.

Frappe already runs a Node/socket.io server (port 9007 on this bench) fed by Redis
pub/sub. We publish onto it so a second tablet repaints the moment another operator
records production -- no polling, no manual refresh.

Which rooms we may use
----------------------
The socket.io server does **not** let a client join an arbitrary room. Its
handlers accept only:

* the user's own room,
* a *doctype* room -- guarded by ``can_subscribe_doctype`` (read permission),
* a *document* room -- guarded by ``can_subscribe_doc`` (permission on that
  document, which is where User Permissions on Company bite),
* task/progress rooms.

So a hand-rolled ``room="outpost:sunrise_foods"`` would be either unjoinable or,
if the server were patched to allow it, unchecked -- a hole straight through
company isolation. We therefore use only the two rooms the server polices:

| Room | Carries | Used by |
|---|---|---|
| ``doc:Work Order/<name>`` | full progress payload | the Work Order screen |
| ``doctype:Work Order`` | a content-free "something changed" nudge | the list screen |

The nudge deliberately carries no company, quantity or item data: every user with
read access to Work Order receives it, so it must reveal nothing. The client then
re-fetches through the REST API, which re-applies permissions and company
isolation.

Two further rules
-----------------
1. **The message is a hint, never the source of truth.** A tablet may miss a
   packet (tunnel, dead wifi, backgrounded browser), so a dropped event costs a
   repaint, not correctness. A UI that trusted the socket to be complete would
   silently show wrong numbers the first time wifi hiccupped.
2. ``after_commit=True`` -- an event must not be announced before the transaction
   that caused it is durable, or a client could re-fetch and read the old state.
"""

import frappe
from frappe.realtime import get_doctype_room
from frappe.utils import flt, now_datetime

from outpost_ops.batch_ops.doctype.batch_ops_settings.batch_ops_settings import get_setting

# Full payload, document-scoped.
EVENT = "outpost_shopfloor_update"
# Content-free nudge, doctype-scoped.
LIST_EVENT = "outpost_shopfloor_list_changed"

WATCHED_DOCTYPE = "Work Order"


def publish_work_order_update(work_order: str, event: str = "updated"):
	"""Announce that a Work Order changed."""
	if not get_setting("realtime_enabled"):
		return

	row = frappe.db.get_value(
		"Work Order",
		work_order,
		["name", "company", "status", "qty", "produced_qty", "process_loss_qty"],
		as_dict=True,
	)
	if not row:
		return

	message = {
		"event": event,
		"work_order": work_order,
		"company": row.company,
		"status": row.status,
		"qty": flt(row.qty),
		"produced_qty": flt(row.produced_qty),
		"rejected_qty": flt(row.process_loss_qty),
		"pending_qty": max(flt(row.qty) - flt(row.produced_qty) - flt(row.process_loss_qty), 0),
		"by": frappe.session.user,
		"at": str(now_datetime()),
	}

	# Document room: only clients that subscribed to this Work Order -- and passed
	# the server's permission check to do so -- receive the numbers.
	frappe.publish_realtime(
		event=EVENT,
		message=message,
		doctype=WATCHED_DOCTYPE,
		docname=work_order,
		after_commit=True,
	)

	# Doctype room: a nudge for list screens. No company, no quantities, nothing
	# that would matter if the wrong person heard it.
	frappe.publish_realtime(
		event=LIST_EVENT,
		message={"doctype": WATCHED_DOCTYPE},
		room=get_doctype_room(WATCHED_DOCTYPE),
		after_commit=True,
	)


def get_socketio_url() -> str:
	"""Where the socket.io server is, from the client's point of view.

	Frappe runs socket.io as a separate Node process on its own port
	(``socketio_port``), while the Python web server answers on another. Two cases:

	* **Development** (``bench serve``): the browser is on e.g. ``:8007`` and must
	  connect to ``:9007``. That is cross-origin, which the socket server allows --
	  its CORS is ``origin: true, credentials: true`` and its auth middleware
	  compares only the *hostname*, not the port.
	* **Production** (nginx): ``/socket.io`` is proxied on the same origin, so the
	  URL carries no explicit port.

	A URL with a port therefore means "dev, swap in the socket port"; without one,
	"same origin, nginx will route it".
	"""
	from urllib.parse import urlparse

	url = frappe.utils.get_url()
	parsed = urlparse(url)
	socketio_port = frappe.conf.socketio_port

	if parsed.port and socketio_port:
		return f"{parsed.scheme}://{parsed.hostname}:{socketio_port}"
	return url


def get_namespace() -> str:
	"""socket.io namespace = the site name.

	Frappe is multi-tenant: one Node process serves every site on the bench and
	separates them by namespace. Connecting to the default ``/`` namespace fails
	authentication outright -- the middleware compares the namespace against the
	site derived from the request.
	"""
	return f"/{frappe.local.site}"


@frappe.whitelist()
def get_subscriptions() -> dict:
	"""Tell the client where to connect and what to subscribe to.

	The client does not invent room names -- it asks. Both room types it is handed
	are re-checked by the socket server on subscribe, so this response is
	convenience, not authorisation.
	"""
	return {
		"url": get_socketio_url(),
		"namespace": get_namespace(),
		"detail_event": EVENT,
		"list_event": LIST_EVENT,
		"doctype": WATCHED_DOCTYPE,
		"subscribe_doctype": "doctype_subscribe",
		"subscribe_doc": "doc_subscribe",
	}
