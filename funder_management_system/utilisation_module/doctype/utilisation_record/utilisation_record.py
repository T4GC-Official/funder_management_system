import frappe  # type: ignore
from frappe import _  # type: ignore
from frappe.model.document import Document  # type: ignore
from frappe.utils import escape_html  # type: ignore

from funder_management_system.utilisation_module.doctype.expense_item.expense_item import (
	get_expense_detail_errors,
)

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
def check_if_child_table_is_updated(document_name):
	try:
		# Fetch the Utilisation Record
		urn_doc = frappe.get_doc("Utilisation Record", document_name)
		if urn_doc.child_table_value_updated:
			logger.info(f"Utilisation Record child table is updated: {urn_doc.name}")
			# Update the child table value to false and save
			urn_doc.child_table_value_updated = False
			urn_doc.save()
			frappe.db.commit()
			return True
		else:
			return False
	except Exception as e:
		logger.error(f"Error in check_if_child_table_is_updated: {e}")
		return False


@frappe.whitelist()
def count_expense_items(urn):
	# Count both Submitted and Cancelled records in one query
	counts = {
		1: frappe.db.count("Expense Item", filters={"urn": urn, "docstatus": 1}),  # Submitted
		2: frappe.db.count("Expense Item", filters={"urn": urn, "docstatus": 2}),  # Cancelled
	}
	return counts
