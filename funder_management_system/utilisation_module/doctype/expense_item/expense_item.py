# Copyright (c) 2025, Tech4Good Community and contributors
# For license information, please see license.txt

import frappe  # type: ignore
from frappe import _  # type: ignore
from frappe.model import no_value_fields, table_fields  # type: ignore
from frappe.model.document import Document  # type: ignore
from frappe.utils import cstr, escape_html, flt, formatdate, getdate  # type: ignore

from funder_management_system.engagement_module.doctype.grant_agreement.grant_agreement import (
	update_total_grant_amount_utilised,
)
from funder_management_system.utils import get_financial_year_for_date, get_quarter_for_date

frappe.utils.logger.set_log_level("DEBUG")  # Ensure debug logs are captured
logger = frappe.logger("expense_item", allow_site=True, file_count=5)
logger_submit = frappe.logger("expense_item_submit", allow_site=True, file_count=5)
logger_update = frappe.logger("update_grant_agreement", allow_site=True, file_count=5)
logger_create = frappe.logger("create_utilisation_entries", allow_site=True, file_count=5)
loger_update_total = frappe.logger("total_grant_amount", allow_site=True, file_count=5)


class ExpenseItem(Document):
	def validate(self):
		"""An expense needs a title, a date and an amount above zero.

		Frappe does not run this on cancel, so an older Expense Item that breaks these
		rules can still be cancelled.
		"""
		errors = get_expense_detail_errors(self)
		if errors:
			frappe.throw(", ".join(errors), title=_("Incomplete Expense"))
		self.follow_amended_date()

	def follow_amended_date(self):
		"""An amended expense with a new date moves to the quarter of that date.

		The date is the only one of the three that can be edited on an Expense Item. The year
		cannot follow it, because the expense is booked against a Budget Plan of one year, so
		a date in another year is refused. An amendment that keeps its date keeps the year
		and quarter it was booked with, whatever they are.
		"""
		if not self.amended_from:
			return

		original = frappe.db.get_value(
			"Expense Item", self.amended_from, ["expense_date", "financial_year", "quarters"], as_dict=True
		)
		if not original:
			return

		if getdate(original.expense_date) == getdate(self.expense_date):
			self.financial_year = original.financial_year
			self.quarters = original.quarters
			return

		booked_year = None
		if self.budget_plan:
			booked_year = frappe.db.get_value("Budget Plan", self.budget_plan, "financial_year")
		booked_year = booked_year or original.financial_year
		year = get_financial_year_for_date(self.expense_date)
		if booked_year and year != booked_year:
			frappe.throw(
				_(
					"The expense date {0} is in {1}, but this expense is booked against {2}. Choose a date in {2}, or cancel this expense and record it again for {1}."
				).format(
					formatdate(self.expense_date), frappe.bold(year), frappe.bold(escape_html(booked_year))
				),
				title=_("Date In Another Financial Year"),
			)

		self.financial_year = booked_year or self.financial_year
		self.quarters = get_quarter_for_date(self.expense_date)

	def on_submit(self):
		"""Count the expense against its tranche and reflect it in the Utilisation Record.

		This runs on the server for every submit (form, list view, API, amended copies),
		so the totals never depend on a follow-up call from the browser.
		"""
		logger_submit.info(f"{frappe.session.user} submitted expense item: {self.name}")
		recalculate_tranche_expenditure(self.grant_agreement, self.grant_agreement_tranche)
		sync_utilisation_row(self, "Amended" if self.amended_from else "Submitted")

	def on_update_after_submit(self):
		"""A receipt or a note added to a submitted expense is shown on its record too."""
		sync_utilisation_row(self, "Amended" if self.amended_from else "Submitted")

	def on_cancel(self):
		logger.info(f"{frappe.session.user} requested to cancel expense item: {self.name}")
		# A tranche that no longer exists must not make the expense impossible to cancel.
		recalculate_tranche_expenditure(self.grant_agreement, self.grant_agreement_tranche, strict=False)
		sync_utilisation_row(self, "Cancelled")
		logger.info(f"Expense item successfully cancelled: {self.name}")

	def on_change(self):
		try:
			flag_utilisation_record_as_updated(self.urn)
			logger.info(f" on_change event triggered for expense item: {self.name}")
		except Exception as e:
			logger.error(f"Error in expense_item on_save: {e}")

	def after_insert(self):
		try:
			flag_utilisation_record_as_updated(self.urn)
			logger.info(f" after_insert event triggered for expense item: {self.name}")
		except Exception as e:
			logger.error(f"Error in expense_item after_insert: {e}")

	def on_trash(self):
		try:
			logger.info(f"{frappe.session.user} requested to delete expense item record: {self.name}")
			utilisation_record = get_utilisation_record(self.urn)
			if not utilisation_record:
				return

			remaining_rows = [
				row
				for row in utilisation_record.utilisation_child_table
				if row.expenditure_record_name != self.name
			]
			if len(remaining_rows) != len(utilisation_record.utilisation_child_table):
				utilisation_record.set("utilisation_child_table", remaining_rows)
				# The record keeps every row that has an Expense Item, except for this one.
				utilisation_record.flags.deleted_expense_item = self.name
				logger.debug(
					f"Expense item {self.name} removed from Utilisation Record {utilisation_record.name}"
				)

			utilisation_record.child_table_value_updated = 1
			utilisation_record.grand_total = get_submitted_total_for_utilisation_record(
				utilisation_record.name
			)
			utilisation_record.save(ignore_permissions=True)
			resequence_expense_items(utilisation_record.name)
			reload_utilisation_record(utilisation_record.name)
		except Exception as e:
			logger.error(f"Error in expense_item on_trash: {e}")
			frappe.log_error(frappe.get_traceback(), f"Expense Item delete sync failed: {self.name}")


@frappe.whitelist()
def create_utilisation_entries(document_name: str):
	"""Create and submit an Expense Item for every "New" row of a Utilisation Record.

	All rows are processed in one unit: if any row fails, nothing from this call is kept,
	so there are never submitted expenses that were not counted against their tranche.
	"""
	ur_doc = frappe.get_doc("Utilisation Record", document_name)
	new_rows = [row for row in ur_doc.utilisation_child_table if row.utilisation_status == "New"]

	if not new_rows:
		logger_create.info(
			f"No new Expense Items Entries were created (Already Processed) for {document_name}"
		)
		frappe.msgprint("No new Expense Items Entries were created (Already Processed)", alert=True)
		return {
			"status": False,
			"message": "No new Expense Items Entries were created (Already Processed)",
		}

	utilisation_entries = []
	carried_fields = get_carried_fields()
	save_point = "create_utilisation_entries"
	frappe.db.savepoint(save_point)
	try:
		for row in new_rows:
			expense_item_doc = frappe.new_doc("Expense Item")
			expense_item_doc.donor = row.donor
			expense_item_doc.grant_agreement = row.grant_agreement
			expense_item_doc.category = row.category
			expense_item_doc.expense_date = row.expense_date
			expense_item_doc.expense_title = row.expense_title
			expense_item_doc.grant_agreement_tranche = row.grant_agreement_tranche
			expense_item_doc.sub_category = row.sub_category
			expense_item_doc.utilised_amount = row.utilised_amount
			expense_item_doc.quarters = row.quarters
			expense_item_doc.budget_plan = row.budget_plan
			expense_item_doc.financial_year = row.financial_year
			expense_item_doc.receipt = row.receipt
			expense_item_doc.notes = row.notes
			for fieldname in carried_fields:
				# An empty one is left to the default the Expense Item has for it.
				if row.get(fieldname) not in (None, ""):
					expense_item_doc.set(fieldname, row.get(fieldname))
			expense_item_doc.urn = ur_doc.name
			expense_item_doc.insert(ignore_permissions=True)
			# Link the row first so that on_submit finds it and marks it as submitted.
			row.db_set("expenditure_record_name", expense_item_doc.name)
			expense_item_doc.submit()
			utilisation_entries.append(expense_item_doc.name)
			logger_create.info(
				f"{len(utilisation_entries)}|Created Expense Item: {expense_item_doc.name} for {row.expense_title}"
			)
	except Exception as e:
		frappe.db.rollback(save_point=save_point)
		logger.error(f"Error creating utilisation records: {e!s}")
		frappe.log_error(frappe.get_traceback(), "Utilisation Creation Error")
		frappe.clear_last_message()
		# Name the row that failed, so it can be corrected or removed from the record.
		frappe.msgprint(
			_("No Expense Items were created because row {0} ({1}) failed: {2}").format(
				row.idx, escape_html(cstr(row.expense_title).strip() or _("no title")), str(e)
			),
			title=_("Utilisation Entries Not Created"),
			indicator="red",
		)
		return {"status": False, "message": f"Error creating utilisation records: {e!s}"}

	count = len(utilisation_entries)
	logger_create.info(f"utilisation entries in Expense Items: {utilisation_entries}")
	reload_utilisation_record(document_name)
	logger_create.info(f"Successfully created {count} utilisation records for {document_name}")
	if count == 1:
		frappe.msgprint(f"{count} Utilisation Entry Created", alert=True)
	else:
		frappe.msgprint(f"{count} Utilisation Entries Created", alert=True)

	return {
		"status": True,
		"message": f"Successfully created {count} utilisation records for {document_name}",
	}


# What a correction may change. The donor, grant, tranche, budget plan and budget line stay as
# booked: an expense is moved by cancelling it and recording a new one.
AMENDABLE_FIELDS = ("expense_title", "expense_date", "utilised_amount", "receipt", "notes")


@frappe.whitelist(methods=["POST"])
def amend_expense_item(expense_item: str, changes: str | dict | None = None):
	"""Replace an Expense Item with a corrected copy, and return the name of the copy.

	A submitted Expense Item is cancelled first; a cancelled one is amended as it is. All of
	it is one unit: when the corrected copy is refused, the original is left as it was, so
	there is never a cancelled expense without its replacement, nor a draft copy that blocks
	the next amendment.

	The caller needs what the Expense Item form asks for: the amend right, the cancel right
	for a submitted expense, and the create and submit rights for the copy.
	"""
	source = frappe.get_doc("Expense Item", expense_item)
	source.check_permission("amend")

	if source.docstatus == 0:
		frappe.throw(_("A draft expense is not amended. Submit it, or change it as it is."))

	replaced_by = frappe.db.get_value("Expense Item", {"amended_from": source.name}, "name")
	if replaced_by:
		frappe.throw(
			_("This expense was already amended as {0}.").format(frappe.bold(escape_html(replaced_by))),
			title=_("Already Amended"),
		)

	changes = frappe.parse_json(changes) or {}
	save_point = "amend_expense_item"
	frappe.db.savepoint(save_point)
	try:
		if source.docstatus == 1:
			source.cancel()

		amended = frappe.copy_doc(source)
		amended.docstatus = 0
		amended.amended_from = source.name
		for fieldname in AMENDABLE_FIELDS:
			if fieldname in changes:
				amended.set(fieldname, changes[fieldname])
		amended.insert()
		amended.submit()
	except Exception:
		frappe.db.rollback(save_point=save_point)
		raise

	logger.info(f"{frappe.session.user} amended expense item {source.name} as {amended.name}")
	return amended.name


def get_carried_fields() -> list[str]:
	"""Fields added through Customize Form that an expense takes from its row to its Expense Item.

	The fields of the app are copied by name where an expense is created and kept in step. A
	site can add its own to both doctypes: one that the row and the Expense Item hold under
	the same fieldname is carried along with them.
	"""
	on_expense_item = {field.fieldname for field in frappe.get_meta("Expense Item").get_custom_fields()}
	return [
		field.fieldname
		for field in frappe.get_meta("Expense Item Child Table").get_custom_fields()
		if field.fieldname in on_expense_item
		and field.fieldtype not in no_value_fields
		and field.fieldtype not in table_fields
	]


def get_expense_detail_errors(doc):
	"""Reasons why an expense's own details cannot be recorded, as a list of messages.

	Works for an Expense Item and for a Utilisation Record row: both hold the title,
	date and amount under the same fieldnames.
	"""
	errors = []
	if not cstr(doc.get("expense_title")).strip():
		errors.append(_("Expense Title is required"))
	if not doc.get("expense_date"):
		errors.append(_("Expense Date is required"))
	if flt(doc.get("utilised_amount")) <= 0:
		errors.append(_("Amount must be more than zero"))
	return errors


def get_submitted_total_for_tranche(grant_agreement_name, grant_agreement_tranche):
	"""Sum of all submitted Expense Items booked against one tranche."""
	result = frappe.db.sql(
		"""
		SELECT SUM(utilised_amount)
		FROM `tabExpense Item`
		WHERE docstatus = 1 AND grant_agreement = %s AND grant_agreement_tranche = %s
		""",
		(grant_agreement_name, grant_agreement_tranche),
	)
	return flt(result[0][0]) if result else 0.0


def get_submitted_total_for_utilisation_record(urn):
	"""Sum of all submitted Expense Items of one Utilisation Record."""
	result = frappe.db.sql(
		"""
		SELECT SUM(utilised_amount)
		FROM `tabExpense Item`
		WHERE urn = %s AND docstatus = 1
		""",
		(urn,),
	)
	return flt(result[0][0]) if result else 0.0


def recalculate_tranche_expenditure(grant_agreement_name, grant_agreement_tranche, strict=True):
	"""Set a tranche's expenditure to the sum of its submitted Expense Items.

	The figure is always derived from the Expense Items themselves instead of being
	increased or decreased step by step, so it cannot drift and repeating the call is harmless.
	"""
	if not grant_agreement_name or not grant_agreement_tranche:
		return

	if not frappe.db.exists("Grant Agreement", grant_agreement_name):
		message = _("Grant Agreement {0} not found").format(grant_agreement_name)
		logger_update.warning(message)
		if strict:
			frappe.throw(message)
		return

	grant_agreement_doc = frappe.get_doc("Grant Agreement", grant_agreement_name)
	tranche = next(
		(row for row in grant_agreement_doc.tranche_table if row.tranche_name == grant_agreement_tranche),
		None,
	)
	if not tranche:
		message = _("Tranche '{0}' not found in Grant Agreement '{1}'").format(
			grant_agreement_tranche, grant_agreement_name
		)
		logger_create.warning(message)
		if strict:
			frappe.throw(message)
		return

	tranche.total_tranche_expenditure = get_submitted_total_for_tranche(
		grant_agreement_name, grant_agreement_tranche
	)
	logger_create.info(
		f"Total expenditure for tranche '{grant_agreement_tranche}' set to {tranche.total_tranche_expenditure}"
	)
	update_total_grant_amount_utilised(grant_agreement_doc)

	# Only the expenditure figures change here. The agreement's own business rules are
	# checked when a person saves it; they must not block recording an expense.
	grant_agreement_doc.flags.ignore_validate = True
	grant_agreement_doc.flags.ignore_mandatory = True
	grant_agreement_doc.flags.ignore_links = True
	grant_agreement_doc.save(ignore_permissions=True)


def update_grant_expenditure(grant_agreement_name, grant_agreement_tranche, amount=None, increase=True):
	"""Kept for backward compatibility: the tranche total is now always recalculated."""
	recalculate_tranche_expenditure(grant_agreement_name, grant_agreement_tranche, strict=False)


def get_utilisation_record(urn):
	if not urn or not frappe.db.exists("Utilisation Record", urn):
		logger.warning(f"Utilisation Record not found: {urn}")
		return None
	return frappe.get_doc("Utilisation Record", urn)


def flag_utilisation_record_as_updated(urn):
	"""Tell open Utilisation Record forms that their expense rows changed, and refresh the total.

	Only these two fields are written. Saving the whole record here checked and rewrote
	every one of its rows, up to three more times for each expense that was created.
	"""
	if not urn or not frappe.db.exists("Utilisation Record", urn):
		logger.warning(f"Utilisation Record not found: {urn}")
		return

	frappe.db.set_value(
		"Utilisation Record",
		urn,
		{
			"child_table_value_updated": 1,
			"grand_total": get_submitted_total_for_utilisation_record(urn),
		},
	)


def sync_utilisation_row(expense_item, status):
	"""Point the Utilisation Record row at this Expense Item and set its status and amount.

	An amended Expense Item has a new name, so its row is found through `amended_from`.
	"""
	utilisation_record = get_utilisation_record(expense_item.urn)
	if not utilisation_record:
		return

	names = {expense_item.name}
	if status != "Cancelled" and expense_item.amended_from:
		names.add(expense_item.amended_from)

	for row in utilisation_record.utilisation_child_table:
		if row.expenditure_record_name in names:
			row.expenditure_record_name = expense_item.name
			row.utilised_amount = expense_item.utilised_amount
			row.utilisation_status = status
			# An amendment may change these on the Expense Item; the row shows what is booked.
			row.expense_title = expense_item.expense_title
			row.expense_date = expense_item.expense_date
			row.financial_year = expense_item.financial_year
			row.quarters = expense_item.quarters
			row.receipt = expense_item.receipt
			row.notes = expense_item.notes
			for fieldname in get_carried_fields():
				row.set(fieldname, expense_item.get(fieldname))
			logger.info(f"Utilisation Child Table record updated: {row.name} -> {status}")
			break

	utilisation_record.child_table_value_updated = 1
	utilisation_record.grand_total = get_submitted_total_for_utilisation_record(utilisation_record.name)
	utilisation_record.save(ignore_permissions=True)


def update_grand_total_in_utilisation_record(urn):
	try:
		grand_total = get_submitted_total_for_utilisation_record(urn)
		frappe.db.set_value("Utilisation Record", urn, "grand_total", grand_total)
		loger_update_total.info(f"Grand total updated for Utilisation Record {urn}: {grand_total}")
	except Exception as e:
		loger_update_total.error(f"Error updating grand total for Utilisation Record {urn}: {e}")
		frappe.log_error(frappe.get_traceback(), f"Grand Total Update Failed for URN: {urn}")


@frappe.whitelist()
def submit_record(document_name: str):
	"""Called by the Expense Item form after a submit.

	The accounting itself happens in `ExpenseItem.on_submit`. This only repeats the same
	recalculation, so calling it once, twice or not at all gives the same totals.
	"""
	document = frappe.get_doc("Expense Item", document_name)
	if document.docstatus != 1:
		return

	logger_submit.info(f"{frappe.session.user} requested to submit expense item: {document.name}")
	recalculate_tranche_expenditure(document.grant_agreement, document.grant_agreement_tranche)
	sync_utilisation_row(document, "Amended" if document.amended_from else "Submitted")


def reload_utilisation_record(document_name):
	frappe.publish_realtime(
		event="reload_utilisation",
		message={"utilisation": document_name},
		user=None,  # or None for all users
	)


def resequence_expense_items(parent_name):
	"""
	Resequence the idx field in 'Expense Item Child Table' for a given parent.
	"""

	if not parent_name:
		frappe.throw("Parent name is required")

	try:
		# Step 1: Initialize the row number variable
		frappe.db.sql("SET @rownum := 0")

		# Step 2: Update idx sequence in correct order
		frappe.db.sql(
			"""
            UPDATE `tabExpense Item Child Table` t
            JOIN (
                SELECT name, (@rownum := @rownum + 1) AS new_idx
                FROM `tabExpense Item Child Table`
                WHERE parent = %s
                ORDER BY creation ASC
            ) ranked ON t.name = ranked.name
            SET t.idx = ranked.new_idx
            WHERE t.parent = %s
        """,
			(parent_name, parent_name),
		)

	except Exception as e:
		frappe.log_error(frappe.get_traceback(), "Error resequencing Expense Items")
		frappe.throw(f"Failed to resequence items: {e!s}")
