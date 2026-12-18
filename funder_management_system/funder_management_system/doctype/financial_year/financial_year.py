# Copyright (c) 2025, Tech4Good Community and contributors
# For license information, please see license.txt
import frappe  # type: ignore
from frappe.model.document import Document  # type: ignore

from funder_management_system.utils import ensure_financial_year, get_financial_year_dates


class FinancialYear(Document):
	def validate(self):
		"""Fill in the April-March dates for a year named like "2025-26".

		The dashboards select agreements by these dates, so a year without them counts nothing.
		"""
		start_date, end_date = get_financial_year_dates(self.financial_year)
		if start_date:
			self.year_start_date = self.year_start_date or start_date
			self.year_end_date = self.year_end_date or end_date


@frappe.whitelist()
def save_financial_year(fiscal_year: str | None = None):
	"""Return the Financial Year for a name like "2025-26", creating it with its dates if needed.

	Anything else (for example the empty value sent when a tranche date is cleared)
	returns None instead of creating a nameless, dateless year.
	"""
	return ensure_financial_year(fiscal_year)
