import frappe
from frappe import _
from frappe.utils.dashboard import cache_source

from funder_management_system.dashboard_access import FUNDRAISING_DASHBOARD, dashboard_method
from funder_management_system.utils import get_current_financial_year

CHART_SOURCE = "Top Donors"


def may_see_chart(*args, **kwargs):
	"""System Managers, and anyone Frappe lets see the chart that is being loaded.

	The chart must really be built on this source: naming some other chart the user may see
	is not a way to these figures.
	"""
	if "System Manager" in frappe.get_roles():
		return True

	chart_name = kwargs.get("chart_name")
	if not chart_name or frappe.db.get_value("Dashboard Chart", chart_name, "source") != CHART_SOURCE:
		return False

	return bool(frappe.has_permission("Dashboard Chart", doc=chart_name))


# The access check sits above cache_source on purpose: a cached answer skips the function body.
@frappe.whitelist()
@dashboard_method(FUNDRAISING_DASHBOARD, also_allow=may_see_chart)
@cache_source
def get(
	chart_name: str | None = None,
	chart: str | dict | None = None,
	no_cache: bool | int | None = None,
	filters: str | list | dict | None = None,
	from_date: str | None = None,
	to_date: str | None = None,
	timespan: str | None = None,
	time_interval: str | None = None,
	heatmap_year: str | int | None = None,
	refresh: bool | int | None = None,
):
	current_fy = get_current_financial_year()

	data = frappe.db.sql(
		"""
        SELECT ga.donor_name, SUM(td.tranche_amount) AS grant_received
        FROM `tabGrant Agreement` ga
        JOIN `tabTranche Details` td ON ga.name = td.parent
        WHERE td.tranche_status IN ('Received - On Time', 'Received - Delayed')
          AND td.tranche_financial_year = %s
        GROUP BY ga.donor_name
        ORDER BY grant_received DESC
        LIMIT 5
    """,
		(current_fy,),
		as_dict=True,
	)
	labels = [row["donor_name"] for row in data]
	datapoints = [row["grant_received"] for row in data]
	return {
		"labels": labels,
		"datasets": [{"name": _("Top 5 Donors"), "values": datapoints}],
	}
