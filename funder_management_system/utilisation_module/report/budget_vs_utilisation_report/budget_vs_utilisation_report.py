import frappe
from frappe import _
from frappe.query_builder.functions import Sum
from frappe.utils import flt

QUARTERS = ("Q1", "Q2", "Q3", "Q4")


def execute(filters=None):
	"""Budget against spending for each submitted Budget Plan, its categories and sub-categories.

	Every cell is a plain name or number. The links, colours and the bold total are drawn in
	the browser, so a name is never read as markup and an export holds clean values.
	"""
	filters = frappe._dict(filters or {})
	# One quarter, or None for the full year.
	period = filters.get("period") if filters.get("period") in QUARTERS else None

	data = get_data(filters, period)
	return get_columns(period), data, None, None, get_summary(data, period)


def get_columns(period=None):
	# The widths add up to a table that fits a 1366 px wide screen without scrolling sideways.
	prefix = f"{period} " if period else ""
	columns = [
		{
			"label": _("Budget Plan / Category / Sub-category"),
			"fieldname": "budget_plan",
			"fieldtype": "Data",
			"width": 300,
		},
		{
			"label": prefix + _("Budget"),
			"fieldname": "allocated_amount",
			"fieldtype": "Currency",
			"width": 126,
		},
		{
			"label": prefix + _("Utilised"),
			"fieldname": "utilised_amount",
			"fieldtype": "Currency",
			"width": 126,
		},
		{
			"label": prefix + _("Remaining"),
			"fieldname": "remaining_amount",
			"fieldtype": "Currency",
			"width": 126,
		},
		{
			"label": prefix + _("Used %"),
			"fieldname": "utilisation_percentage",
			"fieldtype": "Percent",
			"width": 100,
		},
	]
	columns += [
		{
			"label": _("{0} used %").format(quarter),
			"fieldname": f"{quarter.lower()}_utilisation_percentage",
			"fieldtype": "Percent",
			"width": 100,
		}
		for quarter in QUARTERS
	]
	return columns


def new_amounts():
	"""Budget and spending of one line, for each quarter.

	An expense with no quarter still counts towards the full year, so it is kept apart.
	"""
	return {"budget": [0.0] * 4, "utilised": [0.0] * 4, "utilised_without_quarter": 0.0}


def add_amounts(total, amounts):
	for index in range(4):
		total["budget"][index] += amounts["budget"][index]
		total["utilised"][index] += amounts["utilised"][index]
	total["utilised_without_quarter"] += amounts["utilised_without_quarter"]


def percentage(utilised, budget):
	"""Share of the budget that is used, as a number.

	None means money was spent where nothing was budgeted: there is no share to show.
	"""
	if budget:
		return round(flt(utilised) / flt(budget) * 100, 2)
	return None if utilised else 0.0


def make_row(label, indent, amounts, period, **extra):
	if period:
		index = QUARTERS.index(period)
		budget = amounts["budget"][index]
		utilised = amounts["utilised"][index]
	else:
		budget = sum(amounts["budget"])
		utilised = sum(amounts["utilised"]) + amounts["utilised_without_quarter"]

	row = {
		"budget_plan": label,
		"indent": indent,
		"allocated_amount": budget,
		"utilised_amount": utilised,
		"remaining_amount": budget - utilised,
		"utilisation_percentage": percentage(utilised, budget),
	}
	for index, quarter in enumerate(QUARTERS):
		key = quarter.lower()
		row[f"{key}_utilisation_percentage"] = percentage(
			amounts["utilised"][index], amounts["budget"][index]
		)
		# Not a column: the browser reads it to tell "nothing spent" from "spent with no budget".
		row[f"{key}_utilised_amount"] = amounts["utilised"][index]
	row.update(extra)
	return row


def get_data(filters, period=None):
	submitted = frappe.get_all(
		"Budget Plan",
		filters={"docstatus": 1},
		fields=["name", "financial_year"],
		order_by="financial_year desc, name asc",
	)
	submitted_names = {plan.name for plan in submitted}
	plans = [
		plan.name
		for plan in submitted
		if (not filters.get("financial_year") or plan.financial_year == filters.get("financial_year"))
		and (not filters.get("budget_plan") or plan.name == filters.get("budget_plan"))
	]

	# plan > category > sub-category > amounts. A dict keeps the order things are added in:
	# budgeted lines first, in the plan's own order, then anything only found on expenses.
	tree = {plan: {} for plan in plans}

	def amounts_of(plan, category, sub_category):
		categories = tree.setdefault(plan, {})
		return categories.setdefault(category, {}).setdefault(sub_category, new_amounts())

	if plans:
		for line in frappe.get_all(
			"Budget Breakdown",
			filters={"parent": ("in", plans), "parenttype": "Budget Plan", "docstatus": 1},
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
			amounts = amounts_of(line.parent, line.budget_category or "", line.budget_sub_category or "")
			for index in range(4):
				amounts["budget"][index] += flt(line.get(f"quarter_{index + 1}_budget"))

	# Spending booked to something that is not a submitted plan: no plan at all, or a plan
	# that has since been deleted. It has no plan year, so the expense's own year decides.
	other_plans = []
	for expense in get_spending():
		plan = expense.budget_plan or ""
		if plan not in submitted_names:
			if filters.get("budget_plan"):
				continue
			if filters.get("financial_year") and expense.financial_year != filters.get("financial_year"):
				continue
			if plan not in other_plans:
				other_plans.append(plan)
		elif plan not in tree:
			continue

		amounts = amounts_of(plan, expense.category or "", expense.sub_category or "")
		if expense.quarters in QUARTERS:
			amounts["utilised"][QUARTERS.index(expense.quarters)] += flt(expense.utilised)
		else:
			amounts["utilised_without_quarter"] += flt(expense.utilised)

	sub_category_labels = get_sub_category_labels(tree)

	data = []
	grand_total = new_amounts()
	for plan in plans + other_plans:
		plan_total = new_amounts()
		rows = []
		for category, sub_categories in tree.get(plan, {}).items():
			category_total = new_amounts()
			sub_rows = []
			for sub_category, amounts in sub_categories.items():
				add_amounts(category_total, amounts)
				sub_rows.append(
					make_row(
						sub_category_labels.get(sub_category) or sub_category or _("No sub-category"),
						2,
						amounts,
						period,
					)
				)
			add_amounts(plan_total, category_total)
			rows.append(make_row(category or _("No category"), 1, category_total, period))
			rows.extend(sub_rows)

		add_amounts(grand_total, plan_total)
		link = {"link_doctype": "Budget Plan", "link_name": plan} if plan in submitted_names else {}
		data.append(make_row(plan or _("No budget plan"), 0, plan_total, period, **link))
		data.extend(rows)

	if data:
		# Added here, not by Frappe: its own total would add each plan to its categories
		# and sub-categories and count everything three times.
		data.append(make_row(_("Total"), 0, grand_total, period, is_total_row=1))

	return data


def get_spending():
	"""Submitted spending, added up for each plan, category, sub-category, quarter and year."""
	expense = frappe.qb.DocType("Expense Item")
	grouping = (
		expense.budget_plan,
		expense.category,
		expense.sub_category,
		expense.quarters,
		expense.financial_year,
	)
	return (
		frappe.qb.from_(expense)
		.select(*grouping, Sum(expense.utilised_amount).as_("utilised"))
		.where(expense.docstatus == 1)
		.groupby(*grouping)
		.orderby(*grouping)
		.run(as_dict=True)
	)


def get_sub_category_labels(tree):
	"""A sub-category is stored as "Rent-Admin"; under its category the report shows "Rent"."""
	names = {
		sub_category
		for categories in tree.values()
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


def get_summary(data, period=None):
	if not data:
		return None

	total = data[-1]
	prefix = f"{period} " if period else ""
	remaining = total["remaining_amount"]
	summary = [
		{"label": prefix + _("Budget"), "value": total["allocated_amount"], "datatype": "Currency"},
		{
			"label": prefix + _("Utilised"),
			"value": total["utilised_amount"],
			"datatype": "Currency",
			"indicator": "Blue",
		},
		{
			"label": prefix + _("Remaining"),
			"value": remaining,
			"datatype": "Currency",
			"indicator": "Green" if remaining >= 0 else "Red",
		},
	]
	if total["utilisation_percentage"] is not None:
		# Sent as text: a summary figure is otherwise shown to the site's float precision.
		summary.append(
			{
				"label": prefix + _("Used"),
				"value": f"{total['utilisation_percentage']:.2f}%",
				"datatype": "Data",
			}
		)
	return summary
