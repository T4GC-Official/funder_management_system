# Copyright (c) 2025, Tech4Good Community and contributors
# For license information, please see license.txt

from collections import defaultdict

import frappe
from frappe import _
from frappe.utils import flt

RECEIVED_STATUSES = ("Received - On Time", "Received - Delayed")


def execute(filters: dict | None = None):
	"""Money committed, received, spent and left for each donor, grant and tranche.

	Every cell is a plain name or number. The links, colours and the bold total are drawn in
	the browser, so a name is never read as markup and an export holds clean values.
	"""
	data = get_data(filters)
	return get_columns(), data, None, None, get_summary(data)


def get_columns():
	return [
		{
			"fieldname": "entity",
			"label": _("Donor / Grant / Tranche"),
			"fieldtype": "Data",
			"width": 310,
		},
		# Aligned here: left to itself, the table reads the empty cells of the first row
		# as numbers and sets both columns to the right.
		{"fieldname": "status", "label": _("Status"), "fieldtype": "Data", "width": 160, "align": "left"},
		{"fieldname": "due_date", "label": _("Due"), "fieldtype": "Date", "width": 110, "align": "left"},
		{"fieldname": "total_amount", "label": _("Committed"), "fieldtype": "Currency", "width": 150},
		{"fieldname": "received_amount", "label": _("Received"), "fieldtype": "Currency", "width": 150},
		{"fieldname": "utilised_amount", "label": _("Utilised"), "fieldtype": "Currency", "width": 150},
		{"fieldname": "available_amount", "label": _("Available"), "fieldtype": "Currency", "width": 150},
	]


def get_data(filters: dict | None = None):
	"""Donors that have a grant, in name order, each with its grants and their tranches.

	Available = Received - Utilised, at every level. Money that has been promised but not
	yet received is not available to spend.
	"""
	filters = frappe._dict(filters or {})

	grant_filters = {}
	if filters.get("donor"):
		grant_filters["donor"] = filters.get("donor")
	if filters.get("grant_status"):
		grant_filters["grant_agreement_status"] = filters.get("grant_status")

	grants = frappe.get_all(
		"Grant Agreement",
		filters=grant_filters,
		fields=[
			"name",
			"donor",
			"grant_name",
			"total_grant_amount",
			"total_tranche_amount_received",
			"total_grant_amount_utilised",
			"grant_agreement_status",
		],
		order_by="grant_name asc, name asc",
	)
	if not grants:
		return []

	tranches_of = defaultdict(list)
	for tranche in frappe.get_all(
		"Tranche Details",
		filters={"parent": ("in", [grant.name for grant in grants]), "parenttype": "Grant Agreement"},
		fields=[
			"parent",
			"tranche_name",
			"tranche_status",
			"tranche_amount",
			"total_tranche_expenditure",
			"due_date",
		],
		order_by="parent asc, idx asc",
	):
		tranches_of[tranche.parent].append(tranche)

	grants_of = defaultdict(list)
	for grant in grants:
		grants_of[grant.donor].append(grant)

	donor_labels = {
		donor.name: donor.donor_name or donor.name
		for donor in frappe.get_all(
			"Donor", filters={"name": ("in", list(grants_of))}, fields=["name", "donor_name"]
		)
	}

	data = []
	grand_total = {"total_amount": 0.0, "received_amount": 0.0, "utilised_amount": 0.0}
	for donor in sorted(grants_of, key=lambda name: (donor_labels.get(name) or name or "").casefold()):
		donor_total = {
			"total_amount": sum(flt(grant.total_grant_amount) for grant in grants_of[donor]),
			"received_amount": sum(flt(grant.total_tranche_amount_received) for grant in grants_of[donor]),
			"utilised_amount": sum(flt(grant.total_grant_amount_utilised) for grant in grants_of[donor]),
		}
		for key in grand_total:
			grand_total[key] += donor_total[key]

		data.append(
			{
				"entity": donor_labels.get(donor) or donor,
				"indent": 0,
				"status": None,
				"due_date": None,
				**donor_total,
				"available_amount": donor_total["received_amount"] - donor_total["utilised_amount"],
				"link_doctype": "Donor",
				"link_name": donor,
			}
		)

		for grant in grants_of[donor]:
			data.append(
				{
					"entity": grant.grant_name or grant.name,
					"indent": 1,
					"status": grant.grant_agreement_status,
					"due_date": None,
					"total_amount": flt(grant.total_grant_amount),
					"received_amount": flt(grant.total_tranche_amount_received),
					"utilised_amount": flt(grant.total_grant_amount_utilised),
					"available_amount": flt(grant.total_tranche_amount_received)
					- flt(grant.total_grant_amount_utilised),
					"link_doctype": "Grant Agreement",
					"link_name": grant.name,
				}
			)

			for tranche in tranches_of[grant.name]:
				is_received = tranche.tranche_status in RECEIVED_STATUSES
				received = flt(tranche.tranche_amount) if is_received else 0
				data.append(
					{
						"entity": tranche.tranche_name,
						"indent": 2,
						"status": tranche.tranche_status,
						"due_date": tranche.due_date,
						"total_amount": flt(tranche.tranche_amount),
						# Empty, not zero, while the tranche is still awaited.
						"received_amount": received if is_received else None,
						"utilised_amount": flt(tranche.total_tranche_expenditure),
						"available_amount": received - flt(tranche.total_tranche_expenditure),
					}
				)

	# Added here, not by Frappe: its own total would add each donor to its grants and
	# tranches and count everything three times.
	data.append(
		{
			"entity": _("Total"),
			"indent": 0,
			"status": None,
			"due_date": None,
			**grand_total,
			"available_amount": grand_total["received_amount"] - grand_total["utilised_amount"],
			"is_total_row": 1,
		}
	)
	return data


def get_summary(data):
	if not data:
		return None

	total = data[-1]
	return [
		{"label": _("Committed"), "value": total["total_amount"], "datatype": "Currency"},
		{
			"label": _("Received"),
			"value": total["received_amount"],
			"datatype": "Currency",
			"indicator": "Blue",
		},
		{"label": _("Utilised"), "value": total["utilised_amount"], "datatype": "Currency"},
		{
			"label": _("Available"),
			"value": total["available_amount"],
			"datatype": "Currency",
			"indicator": "Green" if total["available_amount"] >= 0 else "Red",
		},
	]


@frappe.whitelist()
def get_donor_options():
	"""Donors that have a grant, for the report's Donor filter.

	The report roles may see donors in this report without being able to open the Donor
	list, so the filter cannot be an ordinary link to Donor.
	"""
	if not frappe.get_doc("Report", "Donation vs Utilisation Report").is_permitted():
		frappe.throw(_("You do not have access to this report."), frappe.PermissionError)

	return frappe.get_all("Grant Agreement", pluck="donor", distinct=True, order_by="donor asc")
