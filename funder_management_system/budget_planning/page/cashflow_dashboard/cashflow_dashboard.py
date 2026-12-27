import frappe
from frappe import _
from frappe.utils import flt

from funder_management_system.dashboard_access import CASHFLOW_DASHBOARD, dashboard_method
from funder_management_system.utils import get_site_currency, normalize_financial_years, total_conversion

dashboard_logger = frappe.logger("dashboard", allow_site=True, file_count=10)


@frappe.whitelist()
@dashboard_method(CASHFLOW_DASHBOARD)
def get_budget_cards(financial_years: str | list | None = None):
	dashboard_logger.info("Fetching budget cards for financial years: %s", financial_years)

	cards = [
		get_total_budget(financial_years),
		# add more cards here
	]

	# Ensure each card has fallback values
	for card in cards:
		card.setdefault("label", _("Value"))
		card.setdefault("fieldtype", "Currency")

	return cards


@frappe.whitelist()
@dashboard_method(CASHFLOW_DASHBOARD)
def get_total_budget(financial_years: str | list | None = None):
	years = normalize_financial_years(financial_years)
	if not years:
		return {"value": "0.00", "label": _("Total Budget"), "fieldtype": "Currency"}

	results = frappe.db.sql(
		"""
		SELECT
			bp.currency,
			SUM(bp.yearly_budget) AS total_budget
		FROM `tabBudget Plan` bp
		WHERE bp.docstatus = 1 AND bp.financial_year IN %(years)s
		GROUP BY bp.currency
		""",
		{"years": tuple(years)},
		as_dict=True,
	)

	if not results:
		return {"value": "0.00", "label": _("Total Budget"), "fieldtype": "Currency"}

	# Budget Plans are kept in the site's currency, so there is one row here. Plans saved in
	# another currency before that rule existed are still counted, as they are in the charts
	# below the card; the total is then shown in the site's currency.
	total_budget = sum(row.total_budget or 0 for row in results)
	currency = results[0].currency if len(results) == 1 else None
	currency = currency or get_site_currency() or "INR"
	symbol = frappe.db.get_value("Currency", currency, "symbol") or ""

	converted = total_conversion(total_budget)

	return {"value": f"{symbol} {converted['value']}", "label": _("Total Budget"), "fieldtype": "Currency"}


@frappe.whitelist()
@dashboard_method(CASHFLOW_DASHBOARD)
def get_budget_category_wise(financial_years: str | list | None = None):
	years = normalize_financial_years(financial_years)
	if not years:
		return default_chart_response(_("Yearly Budget Plan Distributed Category Wise"))

	# Budget Breakdown rows also belong to Budget Plan Templates and Expenses, and a
	# template can be given the same name as a plan. Only the plan's own rows are counted.
	results = frappe.db.sql(
		"""
		SELECT
			bd.budget_category,
			SUM(bd.sub_total) AS total_sub_total
		FROM `tabBudget Breakdown` bd
		JOIN `tabBudget Plan` bp ON bd.parent = bp.name AND bd.parenttype = 'Budget Plan'
		WHERE bp.docstatus = 1 AND bp.financial_year IN %(years)s
		GROUP BY bd.budget_category
		ORDER BY total_sub_total DESC
		""",
		{"years": tuple(years)},
		as_dict=True,
	)

	labels = [row["budget_category"] for row in results]
	datapoints = [row["total_sub_total"] for row in results]

	return {
		"labels": labels,
		"datasets": [{"name": _("Yearly Budget Plan Distributed Category Wise"), "values": datapoints}],
	}


@frappe.whitelist()
@dashboard_method(CASHFLOW_DASHBOARD)
def get_budget_sub_category_wise(financial_years: str | list | None = None):
	years = normalize_financial_years(financial_years)
	if not years:
		return default_chart_response(_("Yearly Budget Plan Distributed Sub Category Wise"))

	results = frappe.db.sql(
		"""
		SELECT
			bd.budget_sub_category,
			SUM(bd.sub_total) AS total_sub_total
		FROM `tabBudget Breakdown` bd
		JOIN `tabBudget Plan` bp ON bd.parent = bp.name AND bd.parenttype = 'Budget Plan'
		WHERE bp.docstatus = 1 AND bp.financial_year IN %(years)s
		GROUP BY bd.budget_sub_category
		ORDER BY total_sub_total DESC
		""",
		{"years": tuple(years)},
		as_dict=True,
	)

	labels = [row["budget_sub_category"] for row in results]
	datapoints = [row["total_sub_total"] for row in results]

	return {
		"labels": labels,
		"datasets": [{"name": _("Yearly Budget Plan Distributed Sub Category Wise"), "values": datapoints}],
	}


@frappe.whitelist()
@dashboard_method(CASHFLOW_DASHBOARD)
def get_budget_level_utilisation(financial_years: str | list | None = None):
	years = normalize_financial_years(financial_years)
	if not years:
		return default_chart_response(_("Yearly Budget Plan Utilisation"))

	# Expenses are summed per plan first (submitted ones only). Joining the expense rows
	# directly would repeat each plan's budget once per expense and inflate "Planned".
	results = frappe.db.sql(
		"""
        SELECT
            bp.financial_year,
            SUM(bp.yearly_budget) AS yearly_budget,
            COALESCE(SUM(ei.utilised_amount), 0) AS total_utilised_amount
        FROM `tabBudget Plan` bp
        LEFT JOIN (
            SELECT budget_plan, SUM(utilised_amount) AS utilised_amount
            FROM `tabExpense Item`
            WHERE docstatus = 1
            GROUP BY budget_plan
        ) ei ON ei.budget_plan = bp.name
        WHERE bp.docstatus = 1 AND bp.financial_year IN %(years)s
        GROUP BY bp.financial_year
        ORDER BY bp.financial_year
    """,
		{"years": tuple(years)},
		as_dict=True,
	)

	labels = [row["financial_year"] for row in results]
	yearly_budget_values = [row["yearly_budget"] for row in results]
	utilised_amount_values = [row["total_utilised_amount"] for row in results]

	return {
		"labels": labels,
		"datasets": [
			{"name": _("Planned Budget"), "values": yearly_budget_values},
			{"name": _("Utilised Budget"), "values": utilised_amount_values},
		],
	}


@frappe.whitelist()
@dashboard_method(CASHFLOW_DASHBOARD)
def get_budget_category_wise_utilisation(financial_years: str | list | None = None):
	years = normalize_financial_years(financial_years)
	if not years:
		return default_chart_response(_("Budget Category Wise Utilisation"))

	# Utilisation and allocation are each totalled per category across every submitted
	# plan of the selected years, so both sides cover the same plans.
	utilised_rows = frappe.db.sql(
		"""
		SELECT ei.category, SUM(ei.utilised_amount) AS amount
		FROM `tabExpense Item` ei
		JOIN `tabBudget Plan` bp ON ei.budget_plan = bp.name
		WHERE bp.docstatus = 1
		AND ei.docstatus = 1
		AND bp.financial_year IN %(years)s
		GROUP BY ei.category
		""",
		{"years": tuple(years)},
		as_dict=True,
	)
	allocated_rows = frappe.db.sql(
		"""
		SELECT bb.budget_category AS category, SUM(bb.sub_total) AS amount
		FROM `tabBudget Breakdown` bb
		JOIN `tabBudget Plan` bp ON bb.parent = bp.name AND bb.parenttype = 'Budget Plan'
		WHERE bp.docstatus = 1
		AND bp.financial_year IN %(years)s
		GROUP BY bb.budget_category
		""",
		{"years": tuple(years)},
		as_dict=True,
	)

	# A category belongs on the chart when it has a budget, spending, or both: a budget
	# with nothing spent against it is as much a finding as spending without a budget.
	totals = {}
	for key, rows in (("utilised", utilised_rows), ("allocated", allocated_rows)):
		for row in rows:
			totals.setdefault(row.category, {"allocated": 0, "utilised": 0})[key] += flt(row.amount)

	labels = sorted(
		totals,
		key=lambda category: (-totals[category]["utilised"], -totals[category]["allocated"], category or ""),
	)

	return {
		"labels": labels,
		"datasets": [
			{"name": _("Allocated Budget"), "values": [totals[category]["allocated"] for category in labels]},
			{"name": _("Utilised Budget"), "values": [totals[category]["utilised"] for category in labels]},
		],
	}


def default_chart_response(name):
	return {"labels": [], "datasets": [{"name": name, "values": []}]}
