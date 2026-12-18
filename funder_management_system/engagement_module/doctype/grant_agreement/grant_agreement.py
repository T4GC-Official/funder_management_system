# Copyright (c) 2025, Tech4Good Community and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document  # type: ignore
from frappe.utils import flt, getdate, today  # type: ignore

from funder_management_system.utils import ensure_financial_year, get_financial_year_for_date

logger_update = frappe.logger("update_grant_agreement", allow_site=True, file_count=10)

RECEIVED_STATUSES = ("Received - On Time", "Received - Delayed")


class GrantAgreement(Document):
	def validate(self):
		"""Enforce the agreement's rules on the server.

		The form applies the same rules in the browser, but imports, API calls and
		background jobs never run form scripts, so they are repeated here.
		"""
		self.validate_amounts_and_dates()
		self.set_tranche_statuses()
		self.set_tranche_financial_years()
		self.validate_tranche_total()
		self.grant_agreement_status = get_grant_agreement_status(
			self.grant_agreement_start_date, self.grant_agreement_end_date
		)
		self.set_totals()

	def validate_amounts_and_dates(self):
		if flt(self.total_grant_amount) <= 0:
			frappe.throw(_("Total Grant Amount should be greater than 0"))

		if (self.total_number_of_tranches or 0) <= 0:
			frappe.throw(_("Total Number of Tranches should be greater than 0"))

		if (
			self.grant_agreement_start_date
			and self.grant_agreement_end_date
			and getdate(self.grant_agreement_end_date) <= getdate(self.grant_agreement_start_date)
		):
			frappe.throw(_("Grant Agreement End Date must be after the Start Date"))

	def set_tranche_statuses(self):
		for tranche in self.tranche_table:
			tranche.tranche_status = get_tranche_status(tranche.due_date, tranche.received_on)

	def set_tranche_financial_years(self):
		"""Attribute a tranche to the year it was received in, or is due in while pending.

		The year is only (re)derived when it is empty or one of its dates changed, so a
		year chosen by hand is kept.
		"""
		previous = {}
		before = self.get_doc_before_save()
		if before:
			previous = {row.name: row for row in before.tranche_table}

		for tranche in self.tranche_table:
			basis_date = tranche.received_on or tranche.due_date
			if not basis_date:
				continue

			old = previous.get(tranche.name)
			dates_changed = bool(
				old
				and (
					_date_or_none(old.received_on) != _date_or_none(tranche.received_on)
					or _date_or_none(old.due_date) != _date_or_none(tranche.due_date)
				)
			)
			if tranche.tranche_financial_year and not dates_changed:
				continue

			tranche.tranche_financial_year = ensure_financial_year(get_financial_year_for_date(basis_date))

	def validate_tranche_total(self):
		total_tranche_amount = sum(flt(tranche.tranche_amount) for tranche in self.tranche_table)
		if total_tranche_amount > flt(self.total_grant_amount):
			frappe.throw(_("Total Tranche Amount cannot be greater than Total Grant Amount"))

	def set_totals(self):
		tranches = self.tranche_table
		received = [tranche for tranche in tranches if tranche.tranche_status in RECEIVED_STATUSES]

		self.total_tranche_amount_received = sum(flt(tranche.tranche_amount) for tranche in received)
		self.total_tranche_progress = f"{len(received)}/{len(tranches)}" if tranches else "0"
		self.total_tranche_progress_percentage = (len(received) / len(tranches)) * 100 if tranches else 0
		update_total_grant_amount_utilised(self)


def _date_or_none(value):
	return getdate(value) if value else None


def get_tranche_status(due_date, received_on, on_date=None):
	"""A tranche with a received date is received, whether or not a due date was entered."""
	if received_on:
		if due_date and getdate(received_on) > getdate(due_date):
			return "Received - Delayed"
		return "Received - On Time"

	if due_date and getdate(due_date) < getdate(on_date or today()):
		return "Pending - Delayed"
	return "Pending - On Time"


def get_grant_agreement_status(start_date, end_date, on_date=None):
	on_date = getdate(on_date or today())
	if start_date and getdate(start_date) > on_date:
		return "Upcoming"
	if start_date and end_date and getdate(start_date) <= on_date <= getdate(end_date):
		return "Active"
	return "Expired"


def update_grant_agreement_statuses():
	"""Age Active / Upcoming / Expired with the calendar.

	The status depends on today's date, so it has to be refreshed by the scheduler:
	otherwise an agreement keeps the status it had the last time somebody saved it.
	"""
	agreements = frappe.get_all(
		"Grant Agreement",
		fields=["name", "grant_agreement_start_date", "grant_agreement_end_date", "grant_agreement_status"],
	)
	for agreement in agreements:
		status = get_grant_agreement_status(
			agreement.grant_agreement_start_date, agreement.grant_agreement_end_date
		)
		if status != agreement.grant_agreement_status:
			frappe.db.set_value(
				"Grant Agreement",
				agreement.name,
				"grant_agreement_status",
				status,
				update_modified=False,
			)
			logger_update.info(f"Grant Agreement {agreement.name} status changed to {status}")


def update_total_grant_amount_utilised(grant_agreement_doc):
	"""Total Grant Utilised % = (total tranche-wise expense / Total Grant Amount) * 100.

	The same formula is shown on the form; it is the single definition used everywhere.
	"""
	total_expenditure = sum(
		flt(tranche.total_tranche_expenditure) for tranche in grant_agreement_doc.tranche_table
	)
	total_grant_amount = flt(grant_agreement_doc.total_grant_amount)
	percentage = round((total_expenditure / total_grant_amount) * 100, 2) if total_grant_amount else 0

	grant_agreement_doc.total_grant_amount_utilised = total_expenditure
	grant_agreement_doc.total_tranche_amount_utilised = percentage
