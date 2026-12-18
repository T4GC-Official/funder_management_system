# Copyright (c) 2025, Tech4Good Community and contributors
# For license information, please see license.txt

# import frappe
import frappe
from frappe import _


def execute(filters: dict | None = None):
	"""Return columns and hierarchical data for the report."""
	columns = get_columns()
	data = get_data()

	return columns, data


def get_columns():
	"""Define report columns."""
	return [
		{"fieldname": "entity", "label": "Entity", "fieldtype": "HTML", "width": 300},
		{"fieldname": "status", "label": "Status", "fieldtype": "Data", "width": 150},
		{"fieldname": "total_amount", "label": "Total Amount", "fieldtype": "Currency", "width": 200},
		{"fieldname": "received_amount", "label": "Amount Received", "fieldtype": "Currency", "width": 200},
		{"fieldname": "utilised_amount", "label": "Utilised Amount", "fieldtype": "Currency", "width": 200},
		{"fieldname": "available_amount", "label": "Available Amount", "fieldtype": "Currency", "width": 200},
		{"fieldname": "over_utilised", "label": "", "fieldtype": "HTML", "width": 10},
	]


RECEIVED_STATUSES = ("Received - On Time", "Received - Delayed")


def availability_indicator(available_amount):
	"""Green while spending is within what has been received, red once it exceeds it."""
	within_funds = available_amount >= 0
	return '<span style="color: {}; font-weight: bold;"><i class="fa fa-arrow-{}"></i></span>'.format(
		"green" if within_funds else "red", "up" if within_funds else "down"
	)


def get_data():
	"""Fetch hierarchical data for the report.

	Available Amount = Amount Received - Utilised Amount, at every level. Money that has
	been promised but not yet received is not available to spend.
	"""
	donors = frappe.get_all("Donor", fields=["name", "donor_name"])
	report_data = []

	for donor in donors:
		grant_agreements = frappe.get_all(
			"Grant Agreement",
			filters={"donor": donor["name"]},
			fields=[
				"name",
				"grant_name",
				"total_grant_amount",
				"total_tranche_amount_received",
				"total_grant_amount_utilised",
				"grant_agreement_status",
			],
		)

		total_amount = sum((grant.total_grant_amount or 0) for grant in grant_agreements)
		received_amount = sum((grant.total_tranche_amount_received or 0) for grant in grant_agreements)
		utilised_amount = sum((grant.total_grant_amount_utilised or 0) for grant in grant_agreements)
		available_amount = received_amount - utilised_amount

		report_data.append(
			{
				"entity": f"<a href='/app/donor/{donor.name}'>Donor - {donor['donor_name']}</a>",
				"indent": 0,
				"status": None,
				"total_amount": total_amount,
				"received_amount": received_amount,
				"utilised_amount": utilised_amount,
				"available_amount": available_amount,
				"over_utilised": availability_indicator(available_amount),
			}
		)

		for grant in grant_agreements:
			available_amount = (grant["total_tranche_amount_received"] or 0) - (
				grant["total_grant_amount_utilised"] or 0
			)
			report_data.append(
				{
					"entity": f"<a href='/app/grant-agreement/{grant['name']}'>GA - {grant['grant_name']}</a>",
					"indent": 1,
					"status": grant["grant_agreement_status"],
					"total_amount": grant["total_grant_amount"],
					"received_amount": grant["total_tranche_amount_received"],
					"utilised_amount": grant["total_grant_amount_utilised"],
					"available_amount": available_amount,
					"over_utilised": availability_indicator(available_amount),
				}
			)

			tranches = frappe.get_all(
				"Tranche Details",
				filters={"parent": grant["name"], "parenttype": "Grant Agreement"},
				fields=["tranche_name", "tranche_status", "tranche_amount", "total_tranche_expenditure"],
				order_by="idx asc",
			)

			for tranche in tranches:
				is_received = tranche["tranche_status"] in RECEIVED_STATUSES
				received_amount = (tranche["tranche_amount"] or 0) if is_received else 0
				available_amount = received_amount - (tranche["total_tranche_expenditure"] or 0)
				report_data.append(
					{
						"entity": '<span style="margin-left: 1em;">&#x21B3;</span>'
						+ f"{tranche['tranche_name']}",
						"indent": 2,
						"status": tranche["tranche_status"],
						"total_amount": tranche["tranche_amount"],
						"received_amount": tranche["tranche_amount"] if is_received else None,
						"utilised_amount": tranche["total_tranche_expenditure"],
						"available_amount": available_amount,
						"over_utilised": availability_indicator(available_amount),
					}
				)

	return report_data
