import frappe
from frappe import _
from frappe.query_builder.functions import Count

from funder_management_system.dashboard_access import DONOR_ACQUISITION_DASHBOARD, dashboard_method
from funder_management_system.utils import normalize_financial_years

dashboard_logger = frappe.logger("dashboard", allow_site=True, file_count=10)

# The stages in the order a lead moves through them, then the two it can be closed as.
PIPELINE = ("New Lead", "Warm Lead", "Hot Lead", "Confirmed Lead", "Cold Lead", "Dropped Lead")
CONFIRMED_STAGES = ["Confirmed Lead"]
CLOSED_STAGES = ["Cold Lead", "Dropped Lead"]


@frappe.whitelist()
@dashboard_method(DONOR_ACQUISITION_DASHBOARD)
def get_number_cards(financial_years: str | list | None = None):
	"""Returns summary cards for the dashboard."""
	dashboard_logger.info("Fetching number cards")
	cards = [
		get_total_leads(financial_years),
		get_conversion_rate_by_fy(financial_years),
		get_churn_rate_fy(financial_years),
	]

	# Ensure each card has a label and fieldtype
	for card in cards:
		card.setdefault("label", _("Value"))
		card.setdefault("fieldtype", "Data")

	return cards


@frappe.whitelist()
@dashboard_method(DONOR_ACQUISITION_DASHBOARD)
def get_total_leads(financial_years: str | list | None = None):
	"""Returns the total number of unique Organisation Leads for the given financial years."""
	years = normalize_financial_years(financial_years)
	dashboard_logger.info(f"[Total Leads] Normalized Financial Years: {years}")

	if not years:
		dashboard_logger.warning("[Total Leads] No financial years provided or normalization failed.")
		return {"value": 0, "label": _("Total Leads"), "fieldtype": "Int"}

	try:
		total_leads = count_leads(years)
		dashboard_logger.info(f"[Total Leads] Found {total_leads} leads for years: {years}")
	except Exception:
		dashboard_logger.error(f"[Total Leads] DB count failed: {frappe.get_traceback()}")
		return {"value": 0, "label": _("Total Leads"), "fieldtype": "Int"}

	return {
		"value": total_leads,
		"label": _("Total Leads"),
		"fieldtype": "Int",
		"footer": reached_out_in(years) if total_leads else "",
	}


@frappe.whitelist()
@dashboard_method(DONOR_ACQUISITION_DASHBOARD)
def get_conversion_rate_by_fy(financial_years: str | list | None = None):
	"""Returns conversion rate as a percent card."""
	years = normalize_financial_years(financial_years)

	if not years:
		return percent_card_response(_("Conversion Rate"), 0)

	total = count_leads(years)
	confirmed = count_leads(years, CONFIRMED_STAGES)

	rate = (confirmed / total * 100) if total else 0
	footer = _("{0} of {1} leads are confirmed").format(confirmed, total) if total else ""
	return percent_card_response(_("Conversion Rate"), rate, footer)


@frappe.whitelist()
@dashboard_method(DONOR_ACQUISITION_DASHBOARD)
def get_churn_rate_fy(financial_years: str | list | None = None):
	"""Returns churn rate as a percent card."""
	years = normalize_financial_years(financial_years)

	if not years:
		return percent_card_response(_("Churn Rate"), 0)

	total = count_leads(years)
	churned = count_leads(years, CLOSED_STAGES)

	churn_rate = (churned / total * 100) if total else 0
	footer = _("{0} of {1} leads are cold or dropped").format(churned, total) if total else ""
	return percent_card_response(_("Churn Rate"), churn_rate, footer)


@frappe.whitelist()
@dashboard_method(DONOR_ACQUISITION_DASHBOARD)
def get_leads_by_category(financial_years: str | list | None = None):
	"""Returns leads grouped by category for charting."""
	return grouped_chart_response(
		group_by="lead_category",
		years=normalize_financial_years(financial_years),
		label=_("Leads by Category"),
	)


@frappe.whitelist()
@dashboard_method(DONOR_ACQUISITION_DASHBOARD)
def get_leads_by_lead_stages(financial_years: str | list | None = None):
	"""Returns leads grouped by lead stage, in the order of the pipeline.

	Every stage is listed, also one that no lead is in, so the list always reads the same way.
	"""
	years = normalize_financial_years(financial_years)
	label = _("Leads by Lead Stages")
	if not years:
		return default_chart_response(label)

	counts = dict.fromkeys(PIPELINE, 0)
	counts.update(count_leads_by("lead_stage", years))
	return chart_response(label, counts)


@frappe.whitelist()
@dashboard_method(DONOR_ACQUISITION_DASHBOARD)
def get_leads_by_thematic_area(financial_years: str | list | None = None):
	"""Returns leads grouped by thematic area."""
	years = normalize_financial_years(financial_years)
	if not years:
		return default_chart_response(_("Leads by Thematic Area"))

	results = frappe.db.sql(
		"""
		SELECT child.thematic_area, COUNT(DISTINCT child.parent) AS count
		FROM `tabThematic Area Child` child
		JOIN `tabOrganisation Lead` parent_doc ON child.parent = parent_doc.name
		WHERE parent_doc.financial_year_of_reachout IN %(years)s
		GROUP BY child.thematic_area
		""",
		{"years": tuple(years)},
		as_dict=True,
	)

	counts = {row["thematic_area"]: row["count"] for row in results}
	return chart_response(_("Leads by Thematic Area"), largest_first(counts))


@frappe.whitelist()
@dashboard_method(DONOR_ACQUISITION_DASHBOARD)
def get_leads_by_sources_of_connection(financial_years: str | list | None = None):
	"""Returns leads grouped by sources of connection."""
	years = normalize_financial_years(financial_years)
	if not years:
		return default_chart_response(_("Leads by Sources of Connection"))

	results = frappe.db.sql(
		"""
		SELECT child.source_of_connection, COUNT(DISTINCT child.parent) AS count
		FROM `tabSource of Connection Child` child
		JOIN `tabOrganisation Lead` parent_doc ON child.parent = parent_doc.name
		WHERE parent_doc.financial_year_of_reachout IN %(years)s
		GROUP BY child.source_of_connection
		""",
		{"years": tuple(years)},
		as_dict=True,
	)

	counts = {row["source_of_connection"]: row["count"] for row in results}
	return chart_response(_("Leads by Sources of Connection"), largest_first(counts))


# ---------- Helper Responses ---------- #


def count_leads(years, lead_stages=None):
	"""Number of leads reached out to in the given years, optionally only in some stages."""
	filters = {"financial_year_of_reachout": ["in", years]}
	if lead_stages:
		filters["lead_stage"] = ["in", lead_stages]
	return frappe.db.count("Organisation Lead", filters)


def reached_out_in(years):
	if len(years) == 1:
		return _("Reached out to in {0}").format(years[0])
	return _("Reached out to in {0} financial years").format(len(years))


def percent_card_response(label, value, footer=""):
	return {"label": label, "value": f"{value:.2f}", "fieldtype": "Percent", "footer": footer}


def default_chart_response(name):
	return {"labels": [], "datasets": [{"name": name, "values": []}]}


def grouped_chart_response(group_by, years, label):
	"""Count the leads of the given years per value of one Organisation Lead field."""
	if not years:
		return default_chart_response(label)

	return chart_response(label, largest_first(count_leads_by(group_by, years)))


def count_leads_by(group_by, years):
	"""Number of leads per value of one field. Leads with no value are counted under None."""
	lead = frappe.qb.DocType("Organisation Lead")
	results = (
		frappe.qb.from_(lead)
		.select(lead[group_by].as_("value"), Count(lead.name).as_("count"))
		.where(lead.financial_year_of_reachout.isin(years))
		.groupby(lead[group_by])
		.run(as_dict=True)
	)

	counts = {}
	for row in results:
		value = row.value or None
		counts[value] = counts.get(value, 0) + row["count"]
	return counts


def largest_first(counts):
	"""The groups with the most leads first; groups of the same size by name."""
	return dict(sorted(counts.items(), key=lambda item: (-item[1], str(item[0] or ""))))


def chart_response(label, counts):
	"""A chart of one series.

	`keys` holds the stored value behind each label, so the page can open the list of those
	leads. Leads that have no value yet are one group with a name, not a blank label; their
	key is None.
	"""
	return {
		"labels": [key or _("Not Set") for key in counts],
		"keys": list(counts),
		"datasets": [{"name": label, "values": list(counts.values())}],
	}
