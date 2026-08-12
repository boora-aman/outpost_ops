# Copyright (c) 2026, Aman Boora and contributors
# For license information, please see license.txt
"""The Batch Label print format.

Created from code rather than shipped as a fixture so that installing the app is
the only setup step -- no "now import these fixtures" line in the README.

Everything the label shows comes from ``batch_ops.label.get_label_context``, the
same function the shop-floor app calls, so a label printed from the Desk and one
printed from a tablet are identical by construction.
"""

import frappe

BATCH_LABEL = "Batch Label"

LABEL_HTML = """
{%- set label = get_batch_label_context(doc.name) -%}
<div class="batch-label">
    <div class="label-left">
        <div class="company">{{ label.company }}</div>
        <div class="item-code">{{ label.item_code }}</div>
        <div class="item-name">{{ label.item_name or "" }}</div>

        <table class="label-table">
            <tr>
                <td class="key">{{ _("Batch") }}</td>
                <td class="value batch-no">{{ label.batch }}</td>
            </tr>
            <tr>
                <td class="key">{{ _("Mfg Date") }}</td>
                <td class="value">{{ frappe.utils.format_date(label.manufacturing_date) }}</td>
            </tr>
            <tr>
                <td class="key">{{ _("Expiry Date") }}</td>
                <td class="value">
                    {%- if label.expiry_date -%}
                        {{ frappe.utils.format_date(label.expiry_date) }}
                    {%- else -%}
                        &mdash;
                    {%- endif -%}
                </td>
            </tr>
            <tr>
                <td class="key">{{ _("Quantity") }}</td>
                <td class="value">{{ label.qty }} {{ label.uom or "" }}</td>
            </tr>
            <tr>
                <td class="key">{{ _("Work Order") }}</td>
                <td class="value">{{ label.work_order }}</td>
            </tr>
        </table>
    </div>

    <div class="label-right">
        {{ batch_qr_svg(label.qr_payload) }}
        <div class="qr-caption">{{ label.batch }}</div>
    </div>
</div>
"""

LABEL_CSS = """
/* 100mm x 60mm thermal label */
@page { size: 100mm 60mm; margin: 0; }

.batch-label {
    width: 100mm;
    height: 60mm;
    padding: 3mm 4mm;
    box-sizing: border-box;
    display: flex;
    justify-content: space-between;
    align-items: flex-start;
    font-family: Helvetica, Arial, sans-serif;
    color: #000;
}

.label-left { flex: 1 1 auto; min-width: 0; }
.label-right { flex: 0 0 26mm; text-align: center; padding-left: 2mm; }
.label-right svg { width: 24mm; height: 24mm; }

.company { font-size: 8pt; text-transform: uppercase; letter-spacing: .4pt; }
.item-code { font-size: 12pt; font-weight: bold; margin-top: .5mm; }
.item-name { font-size: 8pt; margin-bottom: 1.5mm; }

.label-table { width: 100%; border-collapse: collapse; }
.label-table td { font-size: 8pt; padding: .3mm 0; vertical-align: top; }
.label-table .key { width: 20mm; color: #333; }
.label-table .value { font-weight: bold; }
.label-table .batch-no { font-size: 10pt; letter-spacing: .3pt; }

.qr-caption { font-size: 6pt; margin-top: .5mm; word-break: break-all; }
"""


def create_batch_label_print_format():
	"""Idempotent: refresh the HTML/CSS if it already exists, otherwise create it."""
	values = {
		"doctype": "Print Format",
		"name": BATCH_LABEL,
		"doc_type": "Production Batch Assignment",
		"module": "Batch Ops",
		"print_format_type": "Jinja",
		"standard": "No",
		"custom_format": 1,
		"disabled": 0,
		"font_size": 8,
		"margin_top": 0,
		"margin_bottom": 0,
		"margin_left": 0,
		"margin_right": 0,
		"html": LABEL_HTML,
		"css": LABEL_CSS,
	}

	if frappe.db.exists("Print Format", BATCH_LABEL):
		doc = frappe.get_doc("Print Format", BATCH_LABEL)
		doc.update(values)
		doc.flags.ignore_permissions = True
		doc.save()
		return

	doc = frappe.get_doc(values)
	doc.flags.ignore_permissions = True
	doc.insert()
