// The year filter, cards, charts and reloading are shared by the three FMS dashboards:
// see public/js/fms_dashboard_page.js.

frappe.pages["donor-acquisition-ma"].on_page_load = function (wrapper) {
	const methods =
		"funder_management_system.donor_acquisition_management.page.donor_acquisition_ma.donor_acquisition_ma";

	wrapper.dashboard = new frappe.fms.DashboardPage(wrapper, {
		title: "Donor Acquisition Dashboard",
		primary_action: { label: "Go to Leads", route: ["List", "Organisation Lead"] },
		cards_method: `${methods}.get_number_cards`,
		cards_template: "donor_acquisition_ma",
		chart_id_prefix: "dashboard-donor-acquisition-chart",
		charts: [
			{
				title: "Sources of Connection Distribution",
				method: `${methods}.get_leads_by_sources_of_connection`,
				type: "bar",
				colors: ["#003366"],
			},
			{
				title: "Thematic Area Distribution",
				method: `${methods}.get_leads_by_thematic_area`,
				type: "donut",
				colors: ["#ff6f61"],
			},
			{
				title: "Leads distribution by Category",
				method: `${methods}.get_leads_by_category`,
				type: "donut",
				colors: ["#7c868e"],
			},
			{
				title: "Lead Funnel Metrics - Stage Wise",
				method: `${methods}.get_leads_by_lead_stages`,
				type: "pie",
				colors: ["#28a745"],
			},
		],
	});
};

frappe.pages["donor-acquisition-ma"].on_page_show = function (wrapper) {
	wrapper.dashboard && wrapper.dashboard.refresh_on_show();
};
