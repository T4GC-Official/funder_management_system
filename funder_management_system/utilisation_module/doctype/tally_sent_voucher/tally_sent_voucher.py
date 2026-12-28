# Copyright (c) 2026, Tech4Good Community and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document


class TallySentVoucher(Document):
	"""One voucher that FMS handed out for Tally. Written only by the expense feed, so that
	nobody can mark an expense as sent, or change what was sent, by hand or through the API."""

	def validate(self):
		if not self.flags.from_feed:
			frappe.throw(_("FMS writes these records itself when expenses go to Tally."))
