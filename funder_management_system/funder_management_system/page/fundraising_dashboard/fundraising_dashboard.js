// The year filter, cards, charts and reloading are shared by the three FMS dashboards:
// see public/js/fms_dashboard_page.js.

frappe.pages["fundraising-dashboard"].on_page_load = function (wrapper) {
	const methods =
		"funder_management_system.funder_management_system.page.fundraising_dashboard.fundraising_dashboard";

	wrapper.dashboard = new frappe.fms.DashboardPage(wrapper, {
		title: "Fundraising Dashboard",
		primary_action: { label: "Go to Grant Agreements", route: ["List", "Grant Agreement"] },
		cards_method: `${methods}.get_number_cards`,
		cards_template: "fundraising_dashboard",
		chart_id_prefix: "dashboard-fundraising-dashboard-chart",
		chart_column_class: "col-md-12",
		chart_box_class: "pl-4",
		shorten_numbers: true,
		charts: [
			{
				title: "Top Donors For Selected Financial Years",
				method: `${methods}.get_top_donors`,
				type: "bar",
				colors: ["#004D4D"],
			},
			{
				title: "Funds Received vs Utilised - Donor Wise For Selected Financial Years",
				method: `${methods}.get_funds_received_vs_utilised`,
				type: "bar",
				colors: ["#B1380B", "#4394E5"],
			},
		],
	});
};

frappe.pages["fundraising-dashboard"].on_page_show = function (wrapper) {
	wrapper.dashboard && wrapper.dashboard.refresh_on_show();
};
