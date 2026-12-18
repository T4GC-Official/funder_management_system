# Copyright (c) 2025, Tech4Good Community and contributors
# For license information, please see license.txt

import frappe
from frappe.model.document import Document
from frappe.utils import add_days, getdate, today


class OrganisationToolkit(Document):
	pass


def send_reminder_for_documents():
	"""Send reminders for documents that are due for renewal."""
	today_date = getdate(today())
	document_list = frappe.get_all("Document List", fields=["name", "owner"])

	for document in document_list:
		document_doc = frappe.get_doc("Document List", document.name)

		for doc in document_doc.get("organisation_docs", []):
			if doc.notification_trigger_date and getdate(doc.notification_trigger_date) == today_date:
				if reminder_already_sent_today(
					document_doc.owner, document_doc.list_name, doc.document_name, today_date
				):
					continue
				create_system_notification(document_doc.owner, document_doc.list_name, doc.document_name)


def get_reminder_subject(list_name, document_name):
	return f"Reminder: {document_name} in {list_name} is due for renewal today"


def reminder_already_sent_today(recipient, list_name, document_name, today_date):
	"""True if this document's renewal reminder has already gone to this user today."""
	return bool(
		frappe.db.exists(
			"Notification Log",
			{
				"for_user": recipient,
				"document_type": "Document List",
				"document_name": list_name,
				"subject": get_reminder_subject(list_name, document_name),
				"creation": [">=", f"{today_date} 00:00:00"],
			},
		)
	)


def create_system_notification(recipient, list_name, document_name):
	"""Create a system notification for the recipient."""
	notification = frappe.get_doc(
		{
			"doctype": "Notification Log",
			"subject": get_reminder_subject(list_name, document_name),
			"email_content": get_reminder_subject(list_name, document_name),
			"for_user": recipient,
			"type": "Alert",
			"document_type": "Document List",
			"document_name": list_name,
		}
	)
	notification.insert(ignore_permissions=True)
	frappe.db.commit()  # Ensure the notification is committed to the database
	frappe.publish_realtime(
		"notification", {"type": "Alert", "message": notification.subject}, user=recipient
	)
