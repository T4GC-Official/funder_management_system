// The year filter, cards, charts and reloading are shared by the three FMS dashboards:
// see public/js/fms_dashboard_page.js.

frappe.pages["donor-acquisition-ma"].on_page_load = function (wrapper) {
	const methods =
		"funder_management_system.donor_acquisition_management.page.donor_acquisition_ma.donor_acquisition_ma";

	const lead_list = (field) => ({
		doctype: "Organisation Lead",
		field,
		years_field: "financial_year_of_reachout",
	});

	wrapper.dashboard = new frappe.fms.DashboardPage(wrapper, {
		title: "Donor Acquisition Dashboard",
		primary_action: { label: "Go to Leads", route: ["List", "Organisation Lead"] },
		cards_method: `${methods}.get_number_cards`,
		cards_template: "donor_acquisition_ma",
		chart_id_prefix: "dashboard-donor-acquisition-chart",
		// Counts of one thing each: lists of bars, in one colour, that open the leads they count.
		charts: [
			{
				title: __("Leads by stage"),
				subtitle: __("In pipeline order"),
				method: `${methods}.get_leads_by_lead_stages`,
				type: "bar-list",
				link: lead_list("lead_stage"),
			},
			{
				title: __("Leads by category"),
				subtitle: __("Largest first"),
				method: `${methods}.get_leads_by_category`,
				type: "bar-list",
				link: lead_list("lead_category"),
			},
			{
				title: __("Leads by source of connection"),
				subtitle: __("Largest first. A lead can have more than one source."),
				method: `${methods}.get_leads_by_sources_of_connection`,
				type: "bar-list",
				link: lead_list("Source of Connection Child.source_of_connection"),
			},
			{
				title: __("Leads by thematic area"),
				subtitle: __("Largest first. A lead can have more than one area."),
				method: `${methods}.get_leads_by_thematic_area`,
				type: "bar-list",
				link: lead_list("Thematic Area Child.thematic_area"),
			},
		],
	});
};

frappe.pages["donor-acquisition-ma"].on_page_show = function (wrapper) {
	wrapper.dashboard && wrapper.dashboard.refresh_on_show();
};
