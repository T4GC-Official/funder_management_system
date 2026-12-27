# Copyright (c) 2025, Tech4Good Community and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.utils import flt

STATUSES = {"Draft": 0, "Submitted": 1, "Cancelled": 2}
QUARTER_FIELDS = tuple(f"total_quarter_{number}_budget" for number in range(1, 5))


def execute(filters=None):
	"""Each Budget Plan with the budget of its categories and sub-categories, by quarter.

	Every cell is a plain name or number. The links, the status colours and the weight of
	the plan rows are drawn in the browser, so a name is never read as markup and an export
	holds clean values.
	"""
	data = get_data(filters)
	return get_columns(), data, None, None, get_summary(data)


def get_columns():
	# The widths add up to a table that fits a 1366 px wide screen without scrolling sideways.
	columns = [
		{
			"fieldname": "name",
			"label": _("Budget Plan / Category / Sub-category"),
			"fieldtype": "Data",
			"width": 300,
		},
		{"fieldname": "docstatus", "label": _("Status"), "fieldtype": "Data", "width": 110, "align": "left"},
		{
			"fieldname": "financial_year",
			"label": _("Financial Year"),
			"fieldtype": "Link",
			"options": "Financial Year",
			"width": 125,
			"align": "left",
		},
	]
	columns += [
		{"fieldname": fieldname, "label": f"Q{number}", "fieldtype": "Currency", "width": 126}
		for number, fieldname in enumerate(QUARTER_FIELDS, start=1)
	]
	columns.append({"fieldname": "total", "label": _("Total"), "fieldtype": "Currency", "width": 145})
	return columns


def make_row(label, indent, quarters, **extra):
	row = {
		"name": label,
		"indent": indent,
		"docstatus": None,
		"financial_year": None,
		"total": sum(quarters),
	}
	row.update(dict(zip(QUARTER_FIELDS, quarters, strict=True)))
	row.update(extra)
	return row


def get_data(filters=None):
	filters = frappe._dict(filters or {})

	plan_filters = {}
	if filters.get("status") in STATUSES:
		plan_filters["docstatus"] = STATUSES[filters.get("status")]
	else:
		# A cancelled plan is listed only when it is asked for.
		plan_filters["docstatus"] = ("in", (STATUSES["Draft"], STATUSES["Submitted"]))
	if filters.get("financial_year"):
		plan_filters["financial_year"] = filters.get("financial_year")

	# Newest year first; within a year submitted plans before drafts, each in name order.
	plans = frappe.get_all(
		"Budget Plan",
		filters=plan_filters,
		fields=["name", "docstatus", "financial_year"],
		order_by="financial_year desc, docstatus desc, name asc",
	)
	if not plans:
		return []

	# plan > category > sub-category > the four quarters, in the plan's own line order.
	# The parent type matters: a Budget Plan Template may carry the same name as a plan,
	# and its lines are kept in the same table.
	lines_of = {plan.name: {} for plan in plans}
	for line in frappe.get_all(
		"Budget Breakdown",
		filters={"parent": ("in", list(lines_of)), "parenttype": "Budget Plan"},
		fields=[
			"parent",
			"budget_category",
			"budget_sub_category",
			"quarter_1_budget",
			"quarter_2_budget",
			"quarter_3_budget",
			"quarter_4_budget",
		],
		order_by="parent asc, idx asc",
	):
		sub_categories = lines_of[line.parent].setdefault(line.budget_category or "", {})
		quarters = sub_categories.setdefault(line.budget_sub_category or "", [0.0] * 4)
		for index in range(4):
			quarters[index] += flt(line.get(f"quarter_{index + 1}_budget"))

	sub_category_labels = get_sub_category_labels(lines_of)
	status_of = {docstatus: status for status, docstatus in STATUSES.items()}

	data = []
	for plan in plans:
		plan_quarters = [0.0] * 4
		rows = []
		for category, sub_categories in lines_of[plan.name].items():
			category_quarters = [sum(quarter) for quarter in zip(*sub_categories.values(), strict=True)]
			plan_quarters = [a + b for a, b in zip(plan_quarters, category_quarters, strict=True)]
			rows.append(make_row(category or _("No category"), 1, category_quarters))
			rows.extend(
				make_row(
					sub_category_labels.get(sub_category) or sub_category or _("No sub-category"),
					2,
					quarters,
				)
				for sub_category, quarters in sub_categories.items()
			)

		data.append(
			make_row(
				plan.name,
				0,
				plan_quarters,
				docstatus=status_of.get(plan.docstatus),
				financial_year=plan.financial_year,
				link_doctype="Budget Plan",
				link_name=plan.name,
			)
		)
		data.extend(rows)

	return data


def get_sub_category_labels(lines_of):
	"""A sub-category is stored as "Rent-Admin"; under its category the report shows "Rent"."""
	names = {
		sub_category
		for categories in lines_of.values()
		for sub_categories in categories.values()
		for sub_category in sub_categories
		if sub_category
	}
	if not names:
		return {}

	return {
		row.name: row.budget_sub_category
		for row in frappe.get_all(
			"Budget Sub-Category",
			filters={"name": ("in", list(names))},
			fields=["name", "budget_sub_category"],
		)
	}


def get_summary(data):
	plans = [row for row in data if row["indent"] == 0]
	if not plans:
		return None

	summary = [{"label": _("Plans"), "value": len(plans), "datatype": "Int"}]
	labels = {
		"Submitted": (_("Submitted budget"), "Blue"),
		"Draft": (_("Draft budget"), None),
		"Cancelled": (_("Cancelled budget"), None),
	}
	for status, (label, indicator) in labels.items():
		budgets = [row["total"] for row in plans if row["docstatus"] == status]
		if budgets:
			item = {"label": label, "value": sum(budgets), "datatype": "Currency"}
			if indicator:
				item["indicator"] = indicator
			summary.append(item)
	return summary
