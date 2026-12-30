# Copyright (c) 2025, Tech4Good Community and contributors
# For license information, please see license.txt

import frappe  # type: ignore
from frappe.model.document import Document  # type: ignore
from frappe.utils import add_days, getdate, now_datetime, today  # type: ignore

NEW_DONOR = "New Donor"


class Donor(Document):
	"""What every donor starts with is set here, so a donor made by confirming a lead, by
	the API or by Data Import is as complete as one saved from the form."""

	def validate(self):
		if not self.donor_status:
			self.donor_status = NEW_DONOR
		self.add_engagement_checklist()
		self.write_history()

	def add_engagement_checklist(self):
		"""A new donor that brings no checklist gets every item of the master."""
		if not self.is_new() or self.engagement_checklist_table:
			return

		for item in frappe.get_all("Engagement Checklist Master", pluck="name"):
			self.append("engagement_checklist_table", {"item": item})

	def write_history(self):
		"""Add a line to the history when the status is not what the last line says."""
		history = self.table_donor_history
		if not history or history[-1].donor_status != self.donor_status:
			self.append(
				"table_donor_history", {"donor_status": self.donor_status, "changed_on": now_datetime()}
			)


def send_engagement_checklist_item_reminders():
	"""Send reminders for engagement checklist items that are due and set their next reminder date.

	Items whose date has already passed are included, so a day on which the job did not
	run (site down, scheduler paused) does not end the reminders for that item.
	"""
	today_date = getdate(today())

	query = """
        SELECT d.name AS donor_name, d.owner, e.name AS item_name, e.item, e.next_reminder_date, e.item_frequency
        FROM `tabDonor` d
        JOIN `tabEngagement Checklist` e ON e.parent = d.name AND e.parenttype = 'Donor'
        WHERE e.next_reminder_date IS NOT NULL AND e.next_reminder_date <= %s
    """

	due_items = frappe.db.sql(query, (today_date,), as_dict=True)

	# Process due items
	for item in due_items:
		# Counted from today, so an overdue item gets one reminder and then moves on,
		# instead of firing every day until it has caught up.
		next_reminder_date = calculate_next_reminder_date(today_date, item["item_frequency"])

		# Create system notification
		create_system_notification(item["owner"], item["item"], item["donor_name"])

		# Update the next reminder date in the child table (Batch Update)
		frappe.db.set_value(
			"Engagement Checklist", item["item_name"], "next_reminder_date", next_reminder_date
		)

	frappe.db.commit()  # Commit once to improve performance


def create_system_notification(recipient, item, donor_name):
	"""Create a system notification for the recipient."""
	notification = frappe.get_doc(
		{
			"doctype": "Notification Log",
			"subject": f"Reminder: {item} for Donor {donor_name}",
			"email_content": f"Reminder: It's time for {item}. Please take necessary action.",
			"for_user": recipient,
			"type": "Alert",
			"document_type": "Donor",
			"document_name": donor_name,
		}
	)
	notification.insert(ignore_permissions=True)
	frappe.db.commit()  # Ensure the notification is committed to the database


def calculate_next_reminder_date(current_date, frequency):
	"""Calculate the next reminder date based on the frequency.

	Returns None when no frequency is set: the item is then a one-off reminder and
	is not scheduled again.
	"""

	if not current_date:
		# Default to today's date if current_date is missing
		current_date = getdate(today())

	if isinstance(current_date, str):
		# Convert string date to datetime.date object
		current_date = getdate(current_date)

	frequency_mapping = {
		"Monthly": 30,
		"Quarterly": 90,
		"Half Yearly": 180,
		"Yearly": 365,
	}

	if frequency not in frequency_mapping:
		return None

	next_reminder_date = add_days(current_date, frequency_mapping[frequency])

	frappe.logger().info(
		f"Calculated next_reminder_date: {next_reminder_date} for frequency: {frequency} (Current Date: {current_date})"
	)

	return next_reminder_date
