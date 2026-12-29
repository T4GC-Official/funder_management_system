# Copyright (c) 2026, Tech4Good Community and contributors
# For license information, please see license.txt

"""Creates the file that adds to Tally what FMS vouchers name: donors and expense heads as
ledgers, grants as cost centres, and the clearing ledger."""

import xml.etree.ElementTree as ET

import frappe
from werkzeug.wrappers import Response

from funder_management_system.tally.expenses import get_expense_ledgers

DEFAULT_COST_CATEGORY = "Primary Cost Category"


@frappe.whitelist()
def download_masters():
	"""Send donors and expense heads (ledgers) and grant agreements (cost centres) as a Tally
	masters file."""
	frappe.has_permission("Tally Settings", "read", throw=True)
	frappe.has_permission("Grant Agreement", "read", throw=True)

	frappe.response["filename"] = "FMS-Masters-for-Tally.xml"
	frappe.response["filecontent"] = build_masters_xml()
	frappe.response["type"] = "download"


@frappe.whitelist(methods=["GET", "POST"])
def list_masters(reply: str = "json"):
	"""Names for the connector and the add-on, which create only what Tally does not have yet."""
	frappe.has_permission("Tally Settings", "read", throw=True)
	frappe.has_permission("Grant Agreement", "read", throw=True)
	masters = get_masters()
	if reply != "xml":
		return masters

	root = ET.Element("FMSMASTERS")
	# DONOR and LEDGER are ledgers with cost centres, CLEARING is a ledger without, GRANT is a
	# cost centre.
	for tag, parent, names in (
		("DONOR", masters["donor_group"], masters["donors"]),
		("GRANT", masters["cost_category"], masters["grants"]),
		("LEDGER", masters["expense_group"], masters["ledgers"]),
		("CLEARING", masters["clearing_group"], [masters["clearing_ledger"]]),
	):
		for name in names:
			item = ET.SubElement(root, "MASTER")
			ET.SubElement(item, "KIND").text = tag
			ET.SubElement(item, "NAME").text = name
			ET.SubElement(item, "UNDER").text = parent
	return Response(ET.tostring(root, encoding="utf-8", xml_declaration=True), mimetype="text/xml")


def get_masters():
	settings = frappe.get_single("Tally Settings")
	return {
		"company": settings.tally_company or "",
		"donor_group": settings.donor_ledger_group or "Indirect Incomes",
		"cost_category": settings.cost_category or DEFAULT_COST_CATEGORY,
		"donors": frappe.get_all("Donor", pluck="name", order_by="name"),
		"grants": frappe.get_all("Grant Agreement", pluck="name", order_by="name"),
		"expense_group": settings.expense_ledger_group or "Indirect Expenses",
		"ledgers": get_expense_ledgers(settings),
		"clearing_group": settings.clearing_ledger_group or "Current Liabilities",
		"clearing_ledger": settings.clearing_ledger or "FMS Expenses Payable",
	}


def build_masters_xml():
	masters = get_masters()
	category = masters["cost_category"]

	envelope = ET.Element("ENVELOPE")
	ET.SubElement(ET.SubElement(envelope, "HEADER"), "TALLYREQUEST").text = "Import Data"
	import_data = ET.SubElement(ET.SubElement(envelope, "BODY"), "IMPORTDATA")
	description = ET.SubElement(import_data, "REQUESTDESC")
	ET.SubElement(description, "REPORTNAME").text = "All Masters"
	if masters["company"]:
		variables = ET.SubElement(description, "STATICVARIABLES")
		ET.SubElement(variables, "SVCURRENTCOMPANY").text = masters["company"]
	data = ET.SubElement(import_data, "REQUESTDATA")

	if category != DEFAULT_COST_CATEGORY:
		_add_master(data, "COSTCATEGORY", category, ALLOCATEREVENUE="Yes")

	for donor in masters["donors"]:
		_add_master(
			data,
			"LEDGER",
			donor,
			PARENT=masters["donor_group"],
			ISCOSTCENTRESON="Yes",
		)
	for grant in masters["grants"]:
		_add_master(data, "COSTCENTRE", grant, CATEGORY=category)
	for ledger in masters["ledgers"]:
		_add_master(
			data,
			"LEDGER",
			ledger,
			PARENT=masters["expense_group"],
			ISCOSTCENTRESON="Yes",
		)
	_add_master(
		data,
		"LEDGER",
		masters["clearing_ledger"],
		PARENT=masters["clearing_group"],
		ISCOSTCENTRESON="No",
	)

	# Tally stores Hindi names and the rupee sign correctly only from UTF-16.
	return ET.tostring(envelope, encoding="utf-16", xml_declaration=True)


def _add_master(data, tag, name, **values):
	message = ET.SubElement(data, "TALLYMESSAGE")
	master = ET.SubElement(message, tag, NAME=name, ACTION="Create")
	ET.SubElement(master, "NAME").text = name
	for key, value in values.items():
		ET.SubElement(master, key).text = value
