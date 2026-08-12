# Copyright (c) 2026, Aman Boora and contributors
# For license information, please see license.txt
"""Batch label data and QR code.

The label is the reason this whole module exists: production cannot start until
the operator can stick a compliant label on the product, and that label needs a
batch number that standard ERPNext would not have created yet.

The QR is generated as **SVG**, not PNG: it needs no image library, stays sharp at
any label size, and renders as vector in the PDF instead of a blurry bitmap.
"""

import io

import frappe
from frappe import _
from frappe.utils import flt, format_date

QR_BOX_SIZE = 3
QR_BORDER = 1


def build_qr_payload(context: dict) -> str:
	"""Compact, scanner-friendly traceability string.

	Deliberately not a URL: a warehouse scanner is often offline, and the point of
	the code is to identify the goods in hand without a server round-trip.
	"""
	parts = [
		f"BATCH:{context.get('batch') or ''}",
		f"ITEM:{context.get('item_code') or ''}",
		f"WO:{context.get('work_order') or ''}",
		f"QTY:{flt(context.get('qty'))}",
		f"MFG:{context.get('manufacturing_date') or ''}",
		f"EXP:{context.get('expiry_date') or ''}",
		f"CO:{context.get('company_abbr') or ''}",
	]
	return "|".join(parts)


def batch_qr_svg(payload: str, box_size: int = QR_BOX_SIZE) -> str:
	"""Inline SVG for ``payload``.

	Returns a readable placeholder rather than raising if the optional ``qrcode``
	dependency is missing -- a missing QR must never block a production label.
	"""
	if not payload:
		return ""

	try:
		import qrcode
		import qrcode.image.svg
	except ImportError:
		return (
			'<div style="font:9px monospace;border:1px dashed #999;padding:4px">'
			+ frappe.utils.escape_html(payload)
			+ "</div>"
		)

	code = qrcode.QRCode(box_size=box_size, border=QR_BORDER)
	code.add_data(payload)
	image = code.make_image(image_factory=qrcode.image.svg.SvgPathImage)

	buffer = io.BytesIO()
	image.save(buffer)
	svg = buffer.getvalue().decode()

	# Strip the XML prolog: this is embedded inside an HTML document, not served
	# as a standalone file.
	return svg.split("?>", 1)[-1].strip()


def get_batch_label_context(assignment: str) -> dict:
	"""Everything the label prints, from one place.

	Named with the ``batch_`` prefix because Frappe registers jinja hook functions
	under their bare ``__name__`` in a namespace shared by every installed app --
	``get_label_context`` would be an accident waiting to happen.

	Used by both the Jinja print format and the shop-floor app, so a label printed
	from the Desk and one printed from a tablet can never disagree.
	"""
	doc = frappe.get_doc("Production Batch Assignment", assignment)
	doc.check_permission("read")

	batch = frappe.get_doc("Batch", doc.batch) if doc.batch else None

	context = {
		"assignment": doc.name,
		"batch": doc.batch,
		"item_code": doc.production_item,
		"item_name": doc.item_name,
		"work_order": doc.work_order,
		"company": doc.company,
		"company_abbr": frappe.db.get_value("Company", doc.company, "abbr"),
		"qty": flt(doc.qty),
		"uom": doc.stock_uom,
		"manufacturing_date": str(batch.manufacturing_date) if batch else str(doc.manufacturing_date),
		"expiry_date": str(batch.expiry_date) if batch and batch.expiry_date else None,
		"status": doc.status,
		"operator": doc.operator,
	}
	context["qr_payload"] = build_qr_payload(context)
	return context


@frappe.whitelist()
def get_label_data(assignment: str) -> dict:
	"""Label payload plus a ready-to-render QR, for the shop-floor app."""
	context = get_batch_label_context(assignment)
	context["qr_svg"] = batch_qr_svg(context["qr_payload"])
	context["manufacturing_date_display"] = format_date(context["manufacturing_date"])
	context["expiry_date_display"] = format_date(context["expiry_date"]) if context["expiry_date"] else "-"
	return context


@frappe.whitelist()
def get_print_url(assignment: str) -> str:
	"""Desk print URL for the Batch Label format."""
	frappe.has_permission("Production Batch Assignment", ptype="print", throw=True)
	return frappe.utils.get_url(
		f"/printview?doctype=Production+Batch+Assignment&name={assignment}"
		f"&format=Batch+Label&no_letterhead=1&_lang=en"
	)
