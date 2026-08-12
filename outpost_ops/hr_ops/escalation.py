# Copyright (c) 2026, Aman Boora and contributors
# For license information, please see license.txt
"""SLA escalation for boarding tasks.

> "If an onboarding task (IT/Admin/Finance) is not completed within a configurable
> number of days, automatically escalate/notify the task owner's manager."

There is nothing like this in hrms: a boarding Task carries an ``exp_end_date`` and
then sits there. If IT never creates the new joiner's email, the first person to
notice is the joiner, on day one.

How the chain is resolved -- all data, no hardcoding:

    Task ──assigned via ToDo──▶ User ──Employee.user_id──▶ Employee
                                                             │
                                                    Employee.reports_to
                                                             ▼
                                                          Manager ──▶ user_id

If no manager can be found (the assignee is not an Employee, or has no
``reports_to``), HR Managers are notified instead when
``notify_hr_managers`` is on -- an unassignable escalation must not vanish
silently.

Run daily by the scheduler; also callable by hand for a support check::

    bench --site <site> execute outpost_ops.hr_ops.escalation.escalate_overdue_boarding_tasks
"""

import frappe
from frappe import _
from frappe.utils import add_days, cint, get_link_to_form, getdate, now_datetime, nowdate

from outpost_ops.hr_ops.doctype.hr_ops_settings.hr_ops_settings import get_setting

OPEN_TASK_STATUS = ("Open", "Working", "Pending Review", "Overdue", "Template")


def escalate_overdue_boarding_tasks(as_on: str | None = None) -> dict:
	"""Notify managers about boarding tasks that have blown their SLA.

	``as_on`` exists so a test can time-travel instead of waiting days.
	"""
	if not get_setting("escalation_enabled"):
		return {"escalated": 0, "skipped": "disabled"}

	as_on = getdate(as_on or nowdate())
	re_escalate_after = cint(get_setting("re_escalate_after_days"))

	escalated = []
	for task in get_overdue_tasks(as_on):
		if not is_due_for_escalation(task, as_on, re_escalate_after):
			continue

		recipients, manager_of = resolve_recipients(task)
		if not recipients:
			continue

		notify(task, recipients, manager_of, as_on)
		record_escalation(task, recipients)
		escalated.append(task.name)

	return {"escalated": len(escalated), "tasks": escalated}


def get_overdue_tasks(as_on) -> list:
	"""Boarding tasks past their due date and still open."""
	return frappe.get_all(
		"Task",
		filters={
			"status": ("in", OPEN_TASK_STATUS),
			"exp_end_date": ("<", as_on),
			"custom_boarding_name": ("is", "set"),
		},
		fields=[
			"name",
			"subject",
			"project",
			"exp_end_date",
			"custom_escalate_after_days",
			"custom_boarding_doctype",
			"custom_boarding_name",
			"custom_escalated_on",
			"company",
			"department",
		],
	)


def is_due_for_escalation(task, as_on, re_escalate_after: int) -> bool:
	"""Past the grace period, and not already chased too recently."""
	grace = cint(task.custom_escalate_after_days) or cint(get_setting("default_sla_days"))
	deadline = add_days(getdate(task.exp_end_date), grace)

	if as_on < getdate(deadline):
		return False

	if not task.custom_escalated_on:
		return True

	if not re_escalate_after:
		# Escalate once only.
		return False

	return as_on >= getdate(add_days(getdate(task.custom_escalated_on), re_escalate_after))


def get_task_assignees(task_name: str) -> list[str]:
	"""Who the task is assigned to, per Frappe's own assignment records."""
	return frappe.get_all(
		"ToDo",
		filters={
			"reference_type": "Task",
			"reference_name": task_name,
			"status": ("!=", "Cancelled"),
		},
		pluck="allocated_to",
	)


def get_manager_user(user: str) -> str | None:
	"""The assignee's manager, resolved through the Employee hierarchy."""
	employee = frappe.db.get_value("Employee", {"user_id": user, "status": "Active"}, "name")
	if not employee:
		return None

	manager = frappe.db.get_value("Employee", employee, "reports_to")
	if not manager:
		return None

	return frappe.db.get_value("Employee", manager, "user_id")


def resolve_recipients(task) -> tuple[list[str], dict[str, str]]:
	"""Managers to notify, and which assignee each one covers."""
	recipients = []
	manager_of = {}

	for assignee in get_task_assignees(task.name):
		manager = get_manager_user(assignee)
		if manager and manager not in recipients:
			recipients.append(manager)
			manager_of[manager] = assignee

	if not recipients and get_setting("notify_hr_managers"):
		# Nobody's manager could be found -- do not let the escalation disappear.
		recipients = get_hr_managers()

	return recipients, manager_of


def get_hr_managers() -> list[str]:
	users = frappe.get_all(
		"Has Role",
		filters={"role": "HR Manager", "parenttype": "User"},
		pluck="parent",
	)
	return [
		user for user in users if user != "Administrator" and frappe.db.get_value("User", user, "enabled")
	]


def notify(task, recipients: list[str], manager_of: dict[str, str], as_on):
	"""One Notification Log per recipient, plus an email.

	A Notification Log shows up in the bell menu inside ERPNext, which is where an
	overdue-task nudge belongs; the email is for the manager who is not logged in.
	"""
	days_late = (getdate(as_on) - getdate(task.exp_end_date)).days
	boarding_link = get_link_to_form(task.custom_boarding_doctype, task.custom_boarding_name)

	for recipient in recipients:
		owner = manager_of.get(recipient)
		subject = _("Overdue onboarding task: {0}").format(task.subject)
		message = (
			_("Task {0} was due on {1} and is {2} day(s) late.").format(
				frappe.bold(task.subject),
				frappe.format_value(task.exp_end_date, {"fieldtype": "Date"}),
				days_late,
			)
			+ "<br>"
			+ (_("Assigned to {0}, who reports to you.").format(frappe.bold(owner)) if owner else "")
			+ "<br>"
			+ _("Boarding record: {0}").format(boarding_link)
		)

		frappe.get_doc(
			{
				"doctype": "Notification Log",
				"for_user": recipient,
				"type": "Alert",
				"subject": subject,
				"email_content": message,
				"document_type": "Task",
				"document_name": task.name,
				"from_user": frappe.session.user,
			}
		).insert(ignore_permissions=True)

		try:
			frappe.sendmail(
				recipients=[recipient],
				subject=subject,
				message=message,
				reference_doctype="Task",
				reference_name=task.name,
				now=False,
			)
		except Exception:
			# A mail-server problem must not abort the rest of the escalation run.
			frappe.log_error(title="Outpost Ops: escalation email failed")


def record_escalation(task, recipients: list[str]):
	frappe.db.set_value(
		"Task",
		task.name,
		{
			"custom_escalated_on": now_datetime(),
			"custom_escalated_to": recipients[0],
		},
		update_modified=False,
	)

	frappe.get_doc(
		{
			"doctype": "Comment",
			"comment_type": "Info",
			"reference_doctype": "Task",
			"reference_name": task.name,
			"content": _("SLA escalation sent to {0}").format(", ".join(recipients)),
		}
	).insert(ignore_permissions=True)


@frappe.whitelist()
def get_overdue_summary(company: str | None = None) -> list[dict]:
	"""Overdue boarding tasks, for the HR dashboard."""
	frappe.has_permission("Task", ptype="read", throw=True)

	filters = {
		"status": ("in", OPEN_TASK_STATUS),
		"exp_end_date": ("<", nowdate()),
		"custom_boarding_name": ("is", "set"),
	}
	if company:
		filters["company"] = company

	rows = frappe.get_list(
		"Task",
		filters=filters,
		fields=[
			"name",
			"subject",
			"exp_end_date",
			"custom_boarding_doctype",
			"custom_boarding_name",
			"custom_escalated_on",
			"custom_escalated_to",
		],
		order_by="exp_end_date asc",
		limit_page_length=50,
		ignore_permissions=False,
	)

	today = getdate(nowdate())
	for row in rows:
		row["days_late"] = (today - getdate(row["exp_end_date"])).days
		row["assignees"] = get_task_assignees(row["name"])

	return rows
