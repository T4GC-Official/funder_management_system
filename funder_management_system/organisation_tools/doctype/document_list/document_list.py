# Copyright (c) 2025, Tech4Good Community and contributors
# For license information, please see license.txt

from frappe.model.document import Document
from frappe.utils import add_days, cint


class DocumentList(Document):
	def validate(self):
		self.set_notification_trigger_dates()

	def set_notification_trigger_dates(self):
		"""Reminder date = renewal date minus the "Notify me before" days.

		When no lead time is entered, a date typed in by hand is left as it is.
		"""
		for row in self.get("organisation_docs", []):
			if row.renewal_date and cint(row.notify_me_before) > 0:
				row.notification_trigger_date = add_days(row.renewal_date, -cint(row.notify_me_before))
