import frappe  # type: ignore
from frappe import _  # type: ignore
from frappe.model.document import Document  # type: ignore
from frappe.query_builder.functions import Sum  # type: ignore
from frappe.utils import escape_html, flt, formatdate  # type: ignore

from funder_management_system.utilisation_module.doctype.expense_item.expense_item import (
	get_expense_detail_errors,
	get_submitted_total_for_tranche,
)
from funder_management_system.utils import get_financial_year_for_date, get_quarter_for_date

frappe.utils.logger.set_log_level("DEBUG")  # Ensure debug logs are captured
logger = frappe.logger("utilisation_record", allow_site=True, file_count=50)


class UtilisationRecord(Document):
	def validate(self):
		self.validate_added_expenses()
		self.keep_recorded_expenses()

	def validate_added_expenses(self):
		"""An expense row must be complete when it is first added to the record.

		Only rows added in this save are checked. Every submit, cancel and delete of an
		Expense Item saves this record again, so a rule on all rows would stop those actions
		on a record that already holds an incomplete row from before the rule existed.
		"""
		before = self.get_doc_before_save()
		existing = {row.name for row in before.utilisation_child_table} if before else set()

		for row in self.utilisation_child_table:
			if row.name in existing or row.utilisation_status != "New":
				continue
			errors = get_expense_detail_errors(row)
			if errors:
				frappe.throw(
					_("Row {0}: {1}").format(row.idx, ", ".join(errors)),
					title=_("Expense Not Added"),
				)
			self.set_period_from_date(row)
			self.validate_budget_line(row)

	def set_period_from_date(self, row):
		"""The financial year and the quarter of an expense are those of its date.

		They are worked out the same way as the financial year of a tranche, so money
		received and money spent are counted in the same years.
		"""
		row.financial_year = get_financial_year_for_date(row.expense_date)
		row.quarters = get_quarter_for_date(row.expense_date)

	def validate_budget_line(self, row):
		"""An expense is booked against a line of a submitted Budget Plan for its year."""

		def refuse(message):
			frappe.throw(_("Row {0}: {1}").format(row.idx, message), title=_("Expense Not Added"))

		plan = None
		if row.budget_plan:
			plan = frappe.db.get_value(
				"Budget Plan", row.budget_plan, ["financial_year", "docstatus"], as_dict=True
			)
		if not plan:
			refuse(_("Budget Plan is required"))

		plan_name = frappe.bold(escape_html(row.budget_plan))
		if plan.docstatus != 1:
			refuse(_("Budget Plan {0} is not submitted").format(plan_name))

		if plan.financial_year != row.financial_year:
			refuse(
				_(
					"the expense date {0} is in {1}, but Budget Plan {2} is for {3}. Choose a date in {3}, or the Budget Plan for {1}."
				).format(
					formatdate(row.expense_date),
					frappe.bold(row.financial_year),
					plan_name,
					frappe.bold(escape_html(plan.financial_year)),
				)
			)

		has_line = (
			row.category
			and row.sub_category
			and frappe.db.exists(
				"Budget Breakdown",
				{
					"parent": row.budget_plan,
					"parenttype": "Budget Plan",
					"budget_category": row.category,
					"budget_sub_category": row.sub_category,
				},
			)
		)
		if not has_line:
			refuse(
				_("Budget Plan {0} has no line for {1} / {2}").format(
					plan_name,
					escape_html(row.category or _("no category")),
					escape_html(row.sub_category or _("no sub-category")),
				)
			)

	def keep_recorded_expenses(self):
		"""A row that has an Expense Item stays on the record and stays linked to it.

		Only a row that was never turned into an Expense Item can be removed here. A submitted
		Expense Item is counted against its tranche, and a cancelled one is the history of
		what was undone: dropping either row would leave an Expense Item that the record no
		longer shows. Such a row goes only when its Expense Item is deleted, which
		`ExpenseItem.on_trash` announces through `flags.deleted_expense_item`.
		"""
		before = self.get_doc_before_save()
		if not before:
			return

		current = {row.name: row.expenditure_record_name for row in self.utilisation_child_table}
		for row in before.utilisation_child_table:
			linked = row.expenditure_record_name
			if not linked or current.get(row.name) == linked:
				continue

			docstatus = frappe.db.get_value("Expense Item", linked, "docstatus")
			if docstatus is None:
				# The Expense Item no longer exists, so there is nothing left to keep in step.
				continue

			if row.name not in current:
				if self.flags.deleted_expense_item == linked:
					continue
			elif docstatus != 1:
				# An amended expense takes over the row of the cancelled one it replaces.
				continue

			frappe.throw(
				_(
					"Row {0}: {1} has an Expense Item and cannot be removed from this record. To undo a submitted expense, cancel its Expense Item."
				).format(row.idx, frappe.bold(escape_html(row.expense_title or linked))),
				title=_("Expense Cannot Be Removed"),
			)


@frappe.whitelist()
def check_if_child_table_is_updated(document_name: str):
	"""Whether the expenses of a record changed since its form last asked. Asking resets it."""
	if not frappe.db.exists("Utilisation Record", document_name):
		return False

	frappe.has_permission("Utilisation Record", "read", doc=document_name, throw=True)
	if not frappe.db.get_value("Utilisation Record", document_name, "child_table_value_updated"):
		return False

	logger.info(f"Utilisation Record child table is updated: {document_name}")
	# Only the marker is reset: the record itself is not saved, so its rows are not checked
	# and rewritten each time a form is opened.
	frappe.db.set_value(
		"Utilisation Record", document_name, "child_table_value_updated", 0, update_modified=False
	)
	return True


@frappe.whitelist()
def count_expense_items(urn: str):
	# Count both Submitted and Cancelled records in one query
	counts = {
		1: frappe.db.count("Expense Item", filters={"urn": urn, "docstatus": 1}),  # Submitted
		2: frappe.db.count("Expense Item", filters={"urn": urn, "docstatus": 2}),  # Cancelled
	}
	return counts


QUARTERS = ("Q1", "Q2", "Q3", "Q4")


@frappe.whitelist()
def get_expense_balances(
	grant_agreement: str | None = None,
	tranche: str | None = None,
	budget_plan: str | None = None,
	category: str | None = None,
	sub_category: str | None = None,
) -> dict:
	"""What a tranche and a budget line hold, and what submitted expenses have used of them.

	The Utilisation Record form shows this beside an expense while it is typed. Expenses
	that are on the form but not submitted yet are not in these figures: the form adds them.

	The caller needs to be allowed to read expenses, and the agreement and plan asked about.
	"""
	frappe.has_permission("Expense Item", "read", throw=True)
	balances = {"tranche": None, "budget_line": None}

	if grant_agreement and tranche:
		frappe.has_permission("Grant Agreement", "read", doc=grant_agreement, throw=True)
		row = frappe.db.get_value(
			"Tranche Details",
			{"parent": grant_agreement, "parenttype": "Grant Agreement", "tranche_name": tranche},
			["tranche_amount", "tranche_status"],
			as_dict=True,
		)
		if row:
			balances["tranche"] = {
				"name": tranche,
				"status": row.tranche_status,
				"amount": flt(row.tranche_amount),
				"spent": get_submitted_total_for_tranche(grant_agreement, tranche),
			}

	if budget_plan and category and sub_category:
		frappe.has_permission("Budget Plan", "read", doc=budget_plan, throw=True)
		lines = frappe.get_all(
			"Budget Breakdown",
			filters={
				"parent": budget_plan,
				"parenttype": "Budget Plan",
				"budget_category": category,
				"budget_sub_category": sub_category,
			},
			fields=["quarter_1_budget", "quarter_2_budget", "quarter_3_budget", "quarter_4_budget"],
		)
		if lines:
			item = frappe.qb.DocType("Expense Item")
			spent = dict(
				frappe.qb.from_(item)
				.select(item.quarters, Sum(item.utilised_amount))
				.where(
					(item.budget_plan == budget_plan)
					& (item.category == category)
					& (item.sub_category == sub_category)
					& (item.docstatus == 1)
				)
				.groupby(item.quarters)
				.run()
			)
			balances["budget_line"] = {
				"planned": {
					quarter: sum(flt(line.get(f"quarter_{number}_budget")) for line in lines)
					for number, quarter in enumerate(QUARTERS, start=1)
				},
				"spent": {quarter: flt(spent.get(quarter)) for quarter in QUARTERS},
			}

	return balances
