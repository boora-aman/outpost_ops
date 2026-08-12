# Copyright (c) 2026, Aman Boora and contributors
# For license information, please see license.txt
"""The HR Central workspace.

> "Create a Centralized HRMS Workspace/Module providing one place to manage the
> employee lifecycle: Employee, Attendance, Leave, PMS, Onboarding, Offboarding,
> Employee Advance, Employee Loan."

Built from code so that installing the app is the only setup step. The tiles are a
Custom HTML Block driven by ``hr_ops.api.get_hr_dashboard`` -- one permission-aware
call -- rather than a dozen Number Cards, because several of the required numbers
(loan outstanding, overdue reviews, advance balances) are sums across documents
that a Number Card cannot express, and a dashboard whose tiles came from twelve
different queries would show twelve different moments in time.
"""

import frappe

WORKSPACE = "HR Central"
DASHBOARD_BLOCK = "HR Central Dashboard"

SHORTCUTS = [
	("Employee", "Employee", "blue"),
	("Employee Onboarding", "Employee Onboarding", "green"),
	("Employee Offboarding", "Employee Offboarding", "orange"),
	("Attendance", "Attendance", "blue"),
	("Leave Application", "Leave Application", "cyan"),
	("Appraisal", "Appraisal", "purple"),
	("Employee Advance", "Employee Advance", "yellow"),
	("Loan", "Loan", "red"),
]

LINK_SECTIONS = [
	(
		"Lifecycle",
		[
			("Employee", "Employee"),
			("Employee Onboarding", "Employee Onboarding"),
			("Employee Offboarding", "Employee Offboarding"),
			("Employee Separation", "Employee Separation"),
			("Exit Interview", "Exit Interview"),
		],
	),
	(
		"Configuration",
		[
			("Onboarding Checklist Template", "Onboarding Checklist Template"),
			("Offboarding Clearance Template", "Offboarding Clearance Template"),
			("HR Ops Settings", "HR Ops Settings"),
			("Department", "Department"),
			("Designation", "Designation"),
		],
	),
	(
		"Attendance and Leave",
		[
			("Attendance", "Attendance"),
			("Leave Application", "Leave Application"),
			("Leave Allocation", "Leave Allocation"),
			("Holiday List", "Holiday List"),
		],
	),
	(
		"Performance and Money",
		[
			("Appraisal", "Appraisal"),
			("Appraisal Cycle", "Appraisal Cycle"),
			("Employee Advance", "Employee Advance"),
			("Expense Claim", "Expense Claim"),
			("Loan", "Loan"),
		],
	),
]

DASHBOARD_HTML = """
<div class="hr-central" data-company="">
    <div class="hrc-toolbar">
        <select class="hrc-company form-control"></select>
        <button class="hrc-refresh btn btn-default btn-sm">Refresh</button>
        <span class="hrc-asof text-muted"></span>
    </div>
    <div class="hrc-groups"></div>
</div>
"""

DASHBOARD_SCRIPT = """
// One call, one moment in time. Every number is permission- and company-filtered
// on the server; nothing is counted in the browser.
//
// `root_element` is the shadow root Frappe hands a Custom HTML Block script -- the
// markup is NOT in the main document, so document.querySelector finds nothing here.
const root = root_element.querySelector('.hr-central');
const groups = root.querySelector('.hrc-groups');
const companySelect = root.querySelector('.hrc-company');

const GROUPS = [
    {key: 'employee', title: 'Employees', tiles: [
        ['total', 'Total'], ['active', 'Active'], ['new_joiners', 'New This Month'],
        ['leaving', 'Leaving'], ['left', 'Left'],
    ]},
    {key: 'attendance', title: 'Attendance Today', tiles: [
        ['present', 'Present'], ['absent', 'Absent'], ['late', 'Late'],
        ['on_leave', 'On Leave'], ['half_day', 'Half Day'],
    ]},
    {key: 'leave', title: 'Leave', tiles: [
        ['pending', 'Pending'], ['approved', 'Approved'], ['rejected', 'Rejected'],
    ]},
    {key: 'pms', title: 'Performance', tiles: [
        ['pending', 'Pending'], ['completed', 'Completed'], ['overdue', 'Overdue'],
    ]},
    {key: 'financial', title: 'Financial', tiles: [
        ['employee_advances', 'Advances'], ['advance_outstanding', 'Advance Outstanding', 'currency'],
        ['employee_loans', 'Loans'], ['loan_outstanding', 'Loan Outstanding', 'currency'],
    ]},
    {key: 'boarding', title: 'Onboarding / Offboarding', tiles: [
        ['onboarding_in_progress', 'Onboarding'], ['onboarding_completed', 'Onboarded'],
        ['offboarding_in_progress', 'Offboarding'], ['offboarding_separated', 'Separated'],
        ['overdue_boarding_tasks', 'Overdue Tasks'],
    ]},
];

function tile(label, value, format) {
    const shown = format === 'currency' ? frappe.format(value, {fieldtype: 'Currency'}) : value;
    const warn = (label === 'Overdue' || label === 'Overdue Tasks') && value > 0 ? ' hrc-warn' : '';
    return `<div class="hrc-tile${warn}"><div class="hrc-value">${shown}</div>
            <div class="hrc-label">${label}</div></div>`;
}

function render(data) {
    groups.innerHTML = GROUPS.map(group => {
        const section = data[group.key] || {};
        const tiles = group.tiles
            .map(([key, label, format]) => tile(label, section[key] ?? 0, format))
            .join('');
        return `<div class="hrc-group"><div class="hrc-group-title">${group.title}</div>
                <div class="hrc-tiles">${tiles}</div></div>`;
    }).join('');
    root.querySelector('.hrc-asof').textContent = 'as on ' + data.as_on;
}

function load() {
    frappe.call({
        method: 'outpost_ops.hr_ops.api.get_hr_dashboard',
        args: {company: companySelect.value || null},
        callback: (r) => r.message && render(r.message),
    });
}

frappe.call('frappe.client.get_list', {
    doctype: 'Company', fields: ['name'], limit_page_length: 0,
}).then(r => {
    const companies = (r.message || []).map(row => row.name);
    companySelect.innerHTML = ['<option value="">All companies</option>']
        .concat(companies.map(name => `<option value="${name}">${name}</option>`)).join('');
    const preferred = frappe.defaults.get_user_default('Company');
    if (preferred && companies.includes(preferred)) companySelect.value = preferred;
    load();
});

companySelect.addEventListener('change', load);
root.querySelector('.hrc-refresh').addEventListener('click', load);
"""

DASHBOARD_STYLE = """
.hr-central { padding: 4px 0 12px; }
.hrc-toolbar { display: flex; align-items: center; gap: 10px; margin-bottom: 12px; }
.hrc-company { max-width: 220px; }
.hrc-groups { display: grid; grid-template-columns: repeat(auto-fit, minmax(280px, 1fr)); gap: 12px; }
.hrc-group { border: 1px solid var(--border-color); border-radius: var(--border-radius-md); padding: 10px 12px; }
.hrc-group-title { font-size: 11px; text-transform: uppercase; letter-spacing: .05em;
    color: var(--text-muted); margin-bottom: 8px; }
.hrc-tiles { display: grid; grid-template-columns: repeat(auto-fit, minmax(78px, 1fr)); gap: 8px; }
.hrc-tile { background: var(--bg-light-gray); border-radius: var(--border-radius-md); padding: 8px; }
.hrc-value { font-size: 18px; font-weight: 700; font-variant-numeric: tabular-nums; }
.hrc-label { font-size: 10px; color: var(--text-muted); text-transform: uppercase; letter-spacing: .04em; }
.hrc-warn .hrc-value { color: var(--red-500); }
"""


def create_hr_workspace():
	create_dashboard_block()
	create_workspace()


def create_dashboard_block():
	"""The tiles. Recreated on every migrate so edits to this file take effect."""
	if not frappe.db.exists("DocType", "Custom HTML Block"):
		return

	values = {
		"html": DASHBOARD_HTML,
		"script": DASHBOARD_SCRIPT,
		"style": DASHBOARD_STYLE,
		"private": 0,
	}

	if frappe.db.exists("Custom HTML Block", DASHBOARD_BLOCK):
		doc = frappe.get_doc("Custom HTML Block", DASHBOARD_BLOCK)
		doc.update(values)
	else:
		# Custom HTML Block is named by prompt, so the name travels as __newname --
		# a plain "name" key is ignored and the row ends up with a hash.
		doc = frappe.get_doc({"doctype": "Custom HTML Block", "__newname": DASHBOARD_BLOCK, **values})

	# Visible to HR, not only to whoever installed the app (a block with no roles is
	# effectively private).
	existing_roles = {row.role for row in doc.get("roles") or []}
	for role in ("HR Manager", "HR User"):
		if frappe.db.exists("Role", role) and role not in existing_roles:
			doc.append("roles", {"role": role})

	doc.flags.ignore_permissions = True
	doc.save()


def create_workspace():
	if frappe.db.exists("Workspace", WORKSPACE):
		frappe.delete_doc("Workspace", WORKSPACE, force=True, ignore_permissions=True)

	workspace = frappe.get_doc(
		{
			"doctype": "Workspace",
			"name": WORKSPACE,
			"title": WORKSPACE,
			"label": WORKSPACE,
			"module": "HR Ops",
			"icon": "users",
			"public": 1,
			"is_hidden": 0,
			"sequence_id": 20,
			"content": frappe.as_json(build_content()),
		}
	)

	# The dashboard block has to be registered in the workspace's own
	# `custom_blocks` child table as well as referenced from the content layout --
	# Frappe reads the child table to decide which blocks it is allowed to render, so
	# a content-only reference silently renders nothing.
	if frappe.db.exists("Custom HTML Block", DASHBOARD_BLOCK):
		# The label must equal what the content layout references: Frappe resolves a
		# content block by matching `label` against the child row, not by name.
		workspace.append("custom_blocks", {"custom_block_name": DASHBOARD_BLOCK, "label": DASHBOARD_BLOCK})

	for label, link_to, color in SHORTCUTS:
		if not frappe.db.exists("DocType", link_to):
			continue
		workspace.append(
			"shortcuts",
			{"label": label, "link_to": link_to, "type": "DocType", "color": color},
		)

	for section, links in LINK_SECTIONS:
		workspace.append(
			"links",
			{
				"label": section,
				"type": "Card Break",
				"onboard": 0,
				"is_query_report": 0,
				"hidden": 0,
			},
		)
		for label, link_to in links:
			if not frappe.db.exists("DocType", link_to):
				continue
			workspace.append(
				"links",
				{
					"label": label,
					"link_to": link_to,
					"link_type": "DocType",
					"type": "Link",
					"onboard": 0,
					"is_query_report": 0,
					"hidden": 0,
				},
			)

	workspace.flags.ignore_permissions = True
	workspace.insert()


def build_content() -> list[dict]:
	"""Workspace layout: a heading, the dashboard block, then shortcuts and links."""
	blocks = [
		{
			"id": "hrc_header",
			"type": "header",
			"data": {"text": "<span class='h4'>HR Central</span>", "col": 12},
		},
		{
			"id": "hrc_para",
			"type": "paragraph",
			"data": {
				"text": "The whole employee lifecycle in one place: joining, attendance, leave, performance, money, and leaving.",
				"col": 12,
			},
		},
	]

	if frappe.db.exists("Custom HTML Block", DASHBOARD_BLOCK):
		blocks.append(
			{
				"id": "hrc_dashboard",
				"type": "custom_block",
				"data": {"custom_block_name": DASHBOARD_BLOCK, "col": 12},
			}
		)

	blocks.append(
		{
			"id": "hrc_shortcuts",
			"type": "header",
			"data": {"text": "<span class='h4'>Shortcuts</span>", "col": 12},
		}
	)
	for label, link_to, _color in SHORTCUTS:
		if frappe.db.exists("DocType", link_to):
			blocks.append(
				{
					"id": f"sc_{frappe.scrub(label)}",
					"type": "shortcut",
					"data": {"shortcut_name": label, "col": 3},
				}
			)

	blocks.append(
		{
			"id": "hrc_links",
			"type": "header",
			"data": {"text": "<span class='h4'>All Documents</span>", "col": 12},
		}
	)
	for section, _links in LINK_SECTIONS:
		blocks.append(
			{"id": f"cd_{frappe.scrub(section)}", "type": "card", "data": {"card_name": section, "col": 4}}
		)

	return blocks
