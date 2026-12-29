# Copyright (c) 2026, Tech4Good Community and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document

from funder_management_system.tally.day_book import normalise

DEFAULTS = {
	"clearing_ledger": "FMS Expenses Payable",
	"clearing_ledger_group": "Current Liabilities",
	"expense_ledger_group": "Indirect Expenses",
}


class TallySettings(Document):
	def validate(self):
		# Settings saved before these fields existed have no value for them.
		for fieldname, value in DEFAULTS.items():
			if not self.get(fieldname):
				self.set(fieldname, value)
		self.check_duplicates("ledger_mapping", "tally_ledger")
		self.check_duplicates("cost_centre_mapping", "tally_cost_centre")
		if normalise(self.clearing_ledger) in {normalise(row.tally_ledger) for row in self.ledger_mapping}:
			frappe.throw(
				_("{0} is the clearing ledger, so it cannot also be an expense ledger.").format(
					frappe.bold(self.clearing_ledger)
				)
			)
		for row in self.ledger_mapping:
			if row.ignore_ledger:
				row.budget_sub_category = None
			elif not row.budget_sub_category:
				frappe.throw(
					_("Row {0}: choose a Budget Sub-Category for {1}, or tick Not a Grant Expense.").format(
						row.idx, frappe.bold(row.tally_ledger)
					)
				)

	def check_duplicates(self, table, fieldname):
		seen = {}
		for row in self.get(table):
			key = normalise(row.get(fieldname))
			if key in seen:
				frappe.throw(
					_("{0} is listed twice, in rows {1} and {2}.").format(
						frappe.bold(row.get(fieldname)), seen[key], row.idx
					)
				)
			seen[key] = row.idx
