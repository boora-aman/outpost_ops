# Copyright (c) 2026, Aman Boora and contributors
# For license information, please see license.txt
"""Data-driven onboarding checklists and SLA escalation.

Two escalated requirements are covered here:

* the checklist must be driven by **Department + Designation** data, with no
  hardcoding per role -- so the tests prove that two joiners with the *same
  designation in different departments* get different checklists;
* an overdue task must escalate to **the task owner's manager** after a
  configurable number of days.
"""

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_days, getdate, nowdate

from outpost_ops.hr_ops.escalation import escalate_overdue_boarding_tasks, get_overdue_summary
from outpost_ops.hr_ops.template import pick_template
from outpost_ops.setup.hr_demo import (
	COMPANY,
	department_name,
	make_onboarding,
	setup_hr_demo,
)

TEMPLATE_DOCTYPE = "Onboarding Checklist Template"
FINANCE_TEMPLATE = "Finance · Senior Accountant"
PRODUCTION_TEMPLATE = "Production · Production Operator"
CATCH_ALL = "Default Onboarding"


class TestOnboardingChecklist(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		setup_hr_demo()
		frappe.db.commit()

	def setUp(self):
		frappe.set_user("Administrator")

	# ------------------------------------------------------------------
	# template matching
	# ------------------------------------------------------------------
	def test_same_designation_in_two_departments_gets_two_checklists(self):
		"""The case hrms cannot express: its templates key off designation only."""
		finance = pick_template(TEMPLATE_DOCTYPE, department_name("Finance"), "Senior Accountant", COMPANY)
		production = pick_template(
			TEMPLATE_DOCTYPE, department_name("Production"), "Production Operator", COMPANY
		)

		self.assertEqual(finance, FINANCE_TEMPLATE)
		self.assertEqual(production, PRODUCTION_TEMPLATE)
		self.assertNotEqual(finance, production)

	def test_unmatched_combination_falls_back_to_the_catch_all(self):
		"""A department nobody wrote a template for still gets a sane checklist."""
		template = pick_template(TEMPLATE_DOCTYPE, department_name("Sales"), "Engineer", COMPANY)
		self.assertEqual(template, CATCH_ALL)

	def test_a_more_specific_template_beats_a_general_one(self):
		"""Department+Designation outranks designation-only at equal priority."""
		designation_only = frappe.get_doc(
			{
				"doctype": TEMPLATE_DOCTYPE,
				"title": "Test Senior Accountant Anywhere",
				"enabled": 1,
				"priority": 10,  # same priority as the Finance template
				"designation": "Senior Accountant",
				"tasks": [{"activity_name": "Generic accountant task", "duration_days": 1}],
			}
		)
		designation_only.restrict_to_company = None
		designation_only.insert()
		self.addCleanup(frappe.delete_doc, TEMPLATE_DOCTYPE, designation_only.name, force=True)

		self.assertEqual(
			pick_template(TEMPLATE_DOCTYPE, department_name("Finance"), "Senior Accountant", COMPANY),
			FINANCE_TEMPLATE,
		)
		# ...and it does win where the specific one does not apply.
		self.assertEqual(
			pick_template(TEMPLATE_DOCTYPE, department_name("Sales"), "Senior Accountant", COMPANY),
			designation_only.name,
		)

	def test_priority_overrides_specificity(self):
		"""An explicit priority is the escape hatch when the ranking is not enough."""
		override = frappe.get_doc(
			{
				"doctype": TEMPLATE_DOCTYPE,
				"title": "Test Override Everything",
				"enabled": 1,
				"priority": 99,
				"tasks": [{"activity_name": "Override task", "duration_days": 1}],
			}
		)
		override.restrict_to_company = None
		override.insert()
		self.addCleanup(frappe.delete_doc, TEMPLATE_DOCTYPE, override.name, force=True)

		self.assertEqual(
			pick_template(TEMPLATE_DOCTYPE, department_name("Finance"), "Senior Accountant", COMPANY),
			override.name,
		)

	def test_a_disabled_template_is_ignored(self):
		template = frappe.get_doc(TEMPLATE_DOCTYPE, FINANCE_TEMPLATE)
		template.enabled = 0
		template.save()
		self.addCleanup(reenable_template, FINANCE_TEMPLATE)

		self.assertEqual(
			pick_template(TEMPLATE_DOCTYPE, department_name("Finance"), "Senior Accountant", COMPANY),
			CATCH_ALL,
		)

	# ------------------------------------------------------------------
	# expansion into the standard document
	# ------------------------------------------------------------------
	def test_onboarding_is_filled_from_the_matching_template(self):
		doc = make_onboarding(designation="Senior Accountant", department="Finance")

		self.assertEqual(doc.custom_checklist_template, FINANCE_TEMPLATE)

		template = frappe.get_doc(TEMPLATE_DOCTYPE, FINANCE_TEMPLATE)
		self.assertEqual(
			[row.activity_name for row in doc.activities],
			[row.activity_name for row in template.tasks],
		)
		self.assertEqual(
			[row.document_name for row in doc.custom_required_documents],
			[row.document_name for row in template.documents],
		)
		self.assertEqual(
			[row.asset_description for row in doc.custom_assets_required],
			[row.asset_description for row in template.assets],
		)

	def test_the_standard_engine_still_creates_the_tasks(self):
		"""We feed hrms better data; we do not replace it."""
		doc = make_onboarding(designation="Production Operator", department="Production")

		self.assertTrue(doc.project, "hrms should have created a Project")
		tasks = frappe.get_all("Task", filters={"project": doc.project}, pluck="name")
		self.assertEqual(len(tasks), len(doc.activities))
		self.assertTrue(all(row.task for row in doc.activities))

	def test_blocking_activities_gate_employee_creation(self):
		"""The standard gate must survive template expansion."""
		from hrms.hr.doctype.employee_onboarding.employee_onboarding import IncompleteTaskError

		doc = make_onboarding(designation="Production Operator", department="Production")
		blocking = [row for row in doc.activities if row.required_for_employee_creation]
		self.assertTrue(blocking, "the Production template should block on document collection")

		self.assertRaises(IncompleteTaskError, doc.validate_employee_creation)

		for row in doc.activities:
			frappe.db.set_value("Task", row.task, "status", "Completed")
		doc.reload()
		doc.validate_employee_creation()  # must not raise

	def test_hand_edits_are_not_overwritten_on_resave(self):
		"""A template is a starting point, not a straitjacket."""
		doc = make_onboarding(designation="Senior Accountant", department="Finance", submit=False)
		original_count = len(doc.activities)

		doc.activities[0].activity_name = "Collect statutory documents (courier)"
		doc.append("activities", {"activity_name": "Extra background check", "duration": 2})
		doc.save()
		doc.reload()

		self.assertEqual(len(doc.activities), original_count + 1)
		self.assertEqual(doc.activities[0].activity_name, "Collect statutory documents (courier)")

	def test_template_application_can_be_switched_off(self):
		frappe.db.set_single_value("HR Ops Settings", "apply_checklist_template", 0)
		self.addCleanup(frappe.db.set_single_value, "HR Ops Settings", "apply_checklist_template", 1)

		doc = make_onboarding(designation="Senior Accountant", department="Finance", submit=False)
		self.assertEqual(doc.activities, [])


class TestBoardingSlaEscalation(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		setup_hr_demo()
		frappe.db.commit()

	def setUp(self):
		frappe.set_user("Administrator")
		# Boarding started three weeks ago, so its tasks are already overdue.
		self.onboarding = make_onboarding(
			designation="Senior Accountant",
			department="Finance",
			boarding_begins_on=add_days(nowdate(), -21),
			joining_in_days=-7,
		)
		self.tasks = frappe.get_all(
			"Task",
			filters={"custom_boarding_name": self.onboarding.name},
			fields=["name", "subject", "exp_end_date", "custom_escalate_after_days"],
		)

	def test_tasks_carry_the_sla_from_the_template(self):
		"""The SLA has to travel from the template row onto the Task."""
		template = frappe.get_doc(TEMPLATE_DOCTYPE, FINANCE_TEMPLATE)
		expected = {row.activity_name: row.escalate_after_days for row in template.tasks}

		for task in self.tasks:
			activity = task.subject.split(" : ")[0]
			self.assertEqual(
				task.custom_escalate_after_days,
				expected[activity],
				f"{activity} did not inherit its SLA",
			)

	def test_an_overdue_task_escalates_to_the_owners_manager(self):
		"""The chain under test: Task → assignee → Employee → reports_to → manager."""
		task = self.tasks[0]
		assign_task(task.name, "it.exec@sunrise.test")

		result = escalate_overdue_boarding_tasks(as_on=nowdate())
		self.assertIn(task.name, result["tasks"], f"nothing escalated: {result}")

		# Sanjay reports to Rahul in the demo data, so Rahul is who gets told.
		notifications = frappe.get_all(
			"Notification Log",
			filters={"document_name": task.name, "for_user": "it.head@sunrise.test"},
			fields=["subject", "email_content"],
		)
		self.assertTrue(notifications, "the manager was not notified")
		self.assertIn("late", notifications[0]["email_content"])

		self.assertTrue(frappe.db.get_value("Task", task.name, "custom_escalated_on"))
		self.assertEqual(
			frappe.db.get_value("Task", task.name, "custom_escalated_to"), "it.head@sunrise.test"
		)

	def test_a_task_inside_its_grace_period_is_left_alone(self):
		"""'Configurable number of days' means the SLA is respected, not ignored."""
		task = self.tasks[0]
		assign_task(task.name, "it.exec@sunrise.test")

		# Due yesterday, with a 5-day grace: nothing should happen yet.
		frappe.db.set_value(
			"Task",
			task.name,
			{"exp_end_date": add_days(nowdate(), -1), "custom_escalate_after_days": 5},
			update_modified=False,
		)

		result = escalate_overdue_boarding_tasks(as_on=nowdate())
		self.assertNotIn(task.name, result["tasks"])
		self.assertFalse(frappe.db.get_value("Task", task.name, "custom_escalated_on"))

	def test_a_completed_task_never_escalates(self):
		task = self.tasks[0]
		assign_task(task.name, "it.exec@sunrise.test")
		frappe.db.set_value("Task", task.name, "status", "Completed")

		result = escalate_overdue_boarding_tasks(as_on=nowdate())
		self.assertNotIn(task.name, result["tasks"])

	def test_escalation_is_not_repeated_immediately(self):
		"""Nagging daily would train managers to ignore it."""
		task = self.tasks[0]
		assign_task(task.name, "it.exec@sunrise.test")

		first = escalate_overdue_boarding_tasks(as_on=nowdate())
		self.assertIn(task.name, first["tasks"])

		second = escalate_overdue_boarding_tasks(as_on=nowdate())
		self.assertNotIn(task.name, second["tasks"])

	def test_escalation_repeats_after_the_configured_interval(self):
		task = self.tasks[0]
		assign_task(task.name, "it.exec@sunrise.test")
		escalate_overdue_boarding_tasks(as_on=nowdate())

		interval = frappe.db.get_single_value("HR Ops Settings", "re_escalate_after_days") or 7
		later = escalate_overdue_boarding_tasks(as_on=add_days(nowdate(), interval + 1))
		self.assertIn(task.name, later["tasks"])

	def test_hr_is_told_when_no_manager_can_be_found(self):
		"""An escalation with nowhere to go must not vanish silently."""
		task = self.tasks[0]
		# Rahul has no reports_to in the demo data.
		assign_task(task.name, "it.head@sunrise.test")

		result = escalate_overdue_boarding_tasks(as_on=nowdate())
		self.assertIn(task.name, result["tasks"])

		notifications = frappe.get_all(
			"Notification Log",
			filters={"document_name": task.name, "for_user": "hr.manager@sunrise.test"},
			pluck="name",
		)
		self.assertTrue(notifications, "HR should have been notified as the fallback")

	def test_escalation_can_be_switched_off(self):
		frappe.db.set_single_value("HR Ops Settings", "escalation_enabled", 0)
		self.addCleanup(frappe.db.set_single_value, "HR Ops Settings", "escalation_enabled", 1)

		assign_task(self.tasks[0].name, "it.exec@sunrise.test")
		result = escalate_overdue_boarding_tasks(as_on=nowdate())

		self.assertEqual(result["escalated"], 0)
		self.assertEqual(result.get("skipped"), "disabled")

	def test_overdue_summary_reports_the_backlog(self):
		summary = get_overdue_summary()
		names = {row["name"] for row in summary}

		self.assertTrue(names.intersection({task.name for task in self.tasks}))
		row = next(row for row in summary if row["name"] == self.tasks[0].name)
		self.assertGreater(row["days_late"], 0)
		self.assertEqual(row["custom_boarding_doctype"], "Employee Onboarding")


# ----------------------------------------------------------------------
def assign_task(task: str, user: str):
	"""Assign through Frappe's own ToDo mechanism -- what the escalation reads."""
	from frappe.desk.form.assign_to import add

	add({"doctype": "Task", "name": task, "assign_to": [user], "notify": 0})


def reenable_template(name: str):
	frappe.db.set_value("Onboarding Checklist Template", name, "enabled", 1)
	frappe.clear_cache(doctype="Onboarding Checklist Template")
