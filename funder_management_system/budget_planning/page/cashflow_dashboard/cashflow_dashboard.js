// The year filter, cards, charts and reloading are shared by the three FMS dashboards:
// see public/js/fms_dashboard_page.js.

frappe.pages["cashflow-dashboard"].on_page_load = function (wrapper) {
	const methods =
		"funder_management_system.budget_planning.page.cashflow_dashboard.cashflow_dashboard";

	wrapper.dashboard = new frappe.fms.DashboardPage(wrapper, {
		title: "Cashflow Dashboard",
		primary_action: { label: "Go to Budget Plan", route: ["List", "Budget Plan"] },
		cards_method: `${methods}.get_budget_cards`,
		cards_template: "cashflow_dashboard",
		chart_id_prefix: "dashboard-cashflow-chart",
		shorten_numbers: true,
		charts: [
			{
				title: "Yearly Budget Plan Distributed Category Wise",
				method: `${methods}.get_budget_category_wise`,
				type: "bar",
				colors: ["#147878"],
			},
			{
				title: "Yearly Budget Plan Distributed Sub Category Wise",
				method: `${methods}.get_budget_sub_category_wise`,
				type: "bar",
				colors: ["#B1380B"],
			},
			{
				title: "Yearly Budget Plan Utilisation",
				method: `${methods}.get_budget_level_utilisation`,
				type: "bar",
				colors: ["#3D7317", "#ff6f61"],
			},
			{
				title: "Yearly Budget Plan Utilisation by Category",
				method: `${methods}.get_budget_category_wise_utilisation`,
				type: "bar",
				colors: ["#707070", "#0066CC"],
			},
		],
	});
};

frappe.pages["cashflow-dashboard"].on_page_show = function (wrapper) {
	wrapper.dashboard && wrapper.dashboard.refresh_on_show();
};
