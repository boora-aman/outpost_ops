app_name = "outpost_ops"
app_title = "Outpost Ops"
app_publisher = "Aman Boora"
app_description = (
	"Advanced ERPNext customizations: batch assignment, shop-floor layer, HR ops, asset capitalization"
)
app_email = "aman.boora@alfastack.in"
app_license = "mit"

required_apps = ["erpnext", "hrms", "lending"]

# Installation
# ------------
after_install = "outpost_ops.install.after_install"
after_migrate = "outpost_ops.install.after_migrate"

# Document Events
# ---------------
doc_events = {
	"Stock Entry": {
		"validate": "outpost_ops.batch_ops.events.stock_entry.validate",
		"on_submit": "outpost_ops.batch_ops.events.stock_entry.on_submit",
		"before_cancel": "outpost_ops.batch_ops.events.stock_entry.before_cancel",
		"on_cancel": "outpost_ops.batch_ops.events.stock_entry.on_cancel",
	},
	# HR: make the standard boarding documents template-driven, and stamp the SLA
	# onto the Tasks the boarding engine creates.
	"Employee Onboarding": {
		"validate": "outpost_ops.hr_ops.events.employee_onboarding.validate",
		"on_submit": "outpost_ops.hr_ops.events.employee_onboarding.on_submit",
	},
	"Employee Separation": {
		"on_submit": "outpost_ops.hr_ops.events.employee_onboarding.separation_on_submit",
	},
	"Work Order": {
		"on_cancel": "outpost_ops.batch_ops.events.work_order.on_cancel",
		"on_update_after_submit": "outpost_ops.batch_ops.events.work_order.on_update_after_submit",
	},
	# Company isolation for batches has to hold in every outward document, not
	# only in manufacturing.
	"Delivery Note": {
		"validate": "outpost_ops.batch_ops.events.transactions.validate_batches",
	},
	"Sales Invoice": {
		"validate": "outpost_ops.batch_ops.events.transactions.validate_batches",
	},
	"Purchase Receipt": {
		"validate": "outpost_ops.batch_ops.events.transactions.validate_batches",
	},
	"Purchase Invoice": {
		"validate": "outpost_ops.batch_ops.events.transactions.validate_batches",
	},
	"Stock Reconciliation": {
		"validate": "outpost_ops.batch_ops.events.transactions.validate_batches",
	},
}

# Jinja helpers available inside print formats and web templates
# ---------------------------------------------------------------
jinja = {
	"methods": [
		"outpost_ops.batch_ops.label.batch_qr_svg",
		"outpost_ops.batch_ops.label.get_batch_label_context",
	],
}

# Read-side company isolation
# ---------------------------
permission_query_conditions = {
	"Batch": "outpost_ops.utils.permissions.batch_query_conditions",
	"Production Batch Assignment": "outpost_ops.utils.permissions.production_batch_assignment_query_conditions",
	"Asset Cost Capitalization": "outpost_ops.utils.permissions.asset_cost_capitalization_query_conditions",
	"Asset Capitalization Audit Log": "outpost_ops.utils.permissions.asset_capitalization_audit_log_query_conditions",
	"Employee Offboarding": "outpost_ops.utils.permissions.employee_offboarding_query_conditions",
}

# Scheduled tasks
# ---------------
scheduler_events = {
	"daily": [
		"outpost_ops.hr_ops.escalation.escalate_overdue_boarding_tasks",
	],
}

has_permission = {
	"Batch": "outpost_ops.utils.permissions.batch_has_permission",
}

# Custom fields are created programmatically in outpost_ops/setup/custom_fields.py
# from after_install and after_migrate, so no Custom Field fixtures are exported --
# one source of truth, and nothing to re-import by hand on a new site.
