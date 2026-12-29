# Copyright (c) 2026, Tech4Good Community and contributors
# For license information, please see license.txt

"""Receives vouchers from the Tally connector and the Tally add-on.

Nothing sent here becomes an expense by itself. It fills a Tally Import, which a person
reviews and imports.
"""

import re
from xml.sax.saxutils import escape

import frappe
from frappe import _
from frappe.utils import get_url_to_form, getdate
from werkzeug.wrappers import Response

from funder_management_system.tally.day_book import DayBookError, read_day_book
from funder_management_system.utilisation_module.doctype.tally_import.tally_import import (
	check_not_running,
	get_earlier_choices,
	is_import_running,
	store_day_book,
)

SOURCES = {"connector": "Tally Connector", "addon": "Tally Add-on"}
COMPANY_ID = re.compile(r"^[0-9a-fA-F-]{36}$")


@frappe.whitelist(methods=["POST"])
def receive_vouchers(
	from_date: str,
	to_date: str,
	company_id: str,
	company: str = "",
	source: str = "connector",
	reply: str = "json",
):
	"""Take every voucher of the period, as Tally XML in the field `file` or as the request body.

	The company name comes as a parameter, or in the XML itself.
	"""
	if reply != "xml":
		return receive(from_date, to_date, company, company_id, source)

	# Tally shows this text to its user, so a refusal is sent as a message and not as a web page.
	try:
		result = receive(from_date, to_date, company, company_id, source)
		return xml_reply(1, result["message"])
	except Exception as e:
		frappe.db.rollback()
		if not isinstance(e, frappe.ValidationError | frappe.PermissionError):
			frappe.log_error(frappe.get_traceback(), "Tally sync failed")
			return xml_reply(0, _("FMS could not process the vouchers. See the Error Log in FMS."))
		return xml_reply(0, frappe.utils.strip_html(str(e)) or _("You do not have permission to do this."))


def receive(from_date, to_date, company, company_id, source):
	if not frappe.has_permission("Tally Import", "create"):
		frappe.throw(_("This FMS user may not send vouchers from Tally."), frappe.PermissionError)
	if source not in SOURCES or not COMPANY_ID.match(company_id):
		frappe.throw(_("The request from Tally is incomplete."))
	from_date, to_date = getdate(from_date), getdate(to_date)
	if not from_date or not to_date or from_date > to_date:
		frappe.throw(_("The period from Tally is not valid."))

	content = get_content()
	try:
		day_book = read_day_book(content, allow_empty=True)
	except DayBookError as e:
		frappe.throw(str(e))
	company = day_book["company"] = company or day_book["company"]
	# Vouchers outside the period would be compared with an incomplete list of expenses.
	day_book["vouchers"] = [v for v in day_book["vouchers"] if from_date <= v["date"] <= to_date]
	if not day_book["vouchers"]:
		return {"name": None, "message": _("Tally has no vouchers in this period.")}

	doc = get_open_import(company_id, from_date, to_date) or frappe.new_doc("Tally Import")
	if is_import_running(doc):
		frappe.throw(_("{0} is being imported now. Try again in a few minutes.").format(doc.name))
	check_not_running(doc)

	before = snapshot(doc)
	doc.update(
		{
			"source": SOURCES[source],
			"whole_period": 1,
			"tally_company": company,
			"tally_company_id": company_id,
			"from_date": from_date,
			"to_date": to_date,
		}
	)
	doc.load_day_book(day_book)
	choices = get_earlier_choices([row.line_key for row in doc.rows])
	if choices:
		doc.load_day_book(day_book, choices)
	doc.complete_rows()

	if doc.is_new() and all(row.status == "Skipped" and row.line_key in choices for row in doc.rows):
		return {"name": None, "message": _("FMS is up to date. There is nothing new to review.")}
	if not doc.is_new() and snapshot(doc) == before:
		return summary(doc, _("No changes since the last sync."))

	save_with_file(doc, content)
	return summary(doc)


def get_content():
	file = frappe.request.files.get("file")
	content = file.stream.read() if file else frappe.request.get_data()
	if not content:
		frappe.throw(_("The request from Tally is empty."))
	return content


def get_open_import(company_id, from_date, to_date):
	"""Repeated syncs keep one list up to date instead of adding a new one each time."""
	name = frappe.db.get_value(
		"Tally Import",
		{
			"source": ["in", list(SOURCES.values())],
			"tally_company_id": company_id,
			"status": ["in", ["Draft", "Partly Imported", "Failed", "Importing"]],
			"from_date": [">=", from_date],
			"to_date": ["<=", to_date],
		},
		order_by="creation desc",
	)
	return frappe.get_doc("Tally Import", name, for_update=True) if name else None


def snapshot(doc):
	return sorted(
		(row.line_key, row.change_type, str(row.voucher_date), row.amount, row.status, row.message or "")
		for row in doc.rows
		if row.status != "Imported"
	)


def save_with_file(doc, content):
	old_file = doc.tally_file
	file = store_day_book(f"Tally-{doc.from_date}-to-{doc.to_date}", content)
	doc.tally_file = file.file_url
	doc.flags.day_book_loaded = True
	doc.save()
	file.db_set({"attached_to_doctype": doc.doctype, "attached_to_name": doc.name})
	if old_file and old_file != file.file_url:
		for name in frappe.get_all(
			"File", filters={"file_url": old_file, "attached_to_name": doc.name}, pluck="name"
		):
			frappe.delete_doc("File", name, ignore_permissions=True)


def summary(doc, message=None):
	return {
		"name": doc.name,
		"ready": doc.ready_count,
		"to_review": doc.review_count,
		"url": get_url_to_form("Tally Import", doc.name),
		"message": message
		or _("{0}: {1} ready to import, {2} to review. Open it in FMS to finish.").format(
			doc.name, doc.ready_count, doc.review_count
		),
	}


def xml_reply(status, message):
	return Response(
		f"<?xml version='1.0' encoding='UTF-8'?><FMSREPLY><RESULT><STATUS>{status}</STATUS>"
		f"<MESSAGE>{escape(message)}</MESSAGE></RESULT></FMSREPLY>",
		mimetype="text/xml",
	)
