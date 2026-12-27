// Copyright (c) 2025, Tech4Good Community and contributors
// For license information, please see license.txt

frappe.query_reports["Budget vs Utilisation Report"] = {
	filters: [
		{
			fieldname: "financial_year",
			label: __("Financial Year"),
			fieldtype: "Link",
			options: "Financial Year",
			// Opens on the current year. Cleared, the report lists every year.
			default: frappe.fms.reports.current_financial_year(),
		},
		{
			fieldname: "budget_plan",
			label: __("Budget Plan"),
			fieldtype: "Link",
			options: "Budget Plan",
			get_query: () => {
				const filters = { docstatus: 1 };
				const financial_year = frappe.query_report.get_filter_value("financial_year");
				if (financial_year) {
					filters.financial_year = financial_year;
				}
				return { filters };
			},
		},
		{
			fieldname: "period",
			label: __("Period"),
			fieldtype: "Select",
			// The amount columns show the full year, or the one quarter picked here.
			options: ["Full year", "Q1", "Q2", "Q3", "Q4"],
			default: "Full year",
		},
	],

	formatter(value, row, column, data, default_formatter) {
		const reports = frappe.fms.reports;
		const special = {
			utilisation_percentage: (percent, row_data) =>
				reports.percent_cell(percent, row_data && row_data.utilised_amount, row_data),
		};
		["q1", "q2", "q3", "q4"].forEach((quarter) => {
			special[`${quarter}_utilisation_percentage`] = (percent, row_data) =>
				reports.percent_cell(
					percent,
					row_data && row_data[`${quarter}_utilised_amount`],
					row_data
				);
		});

		return reports.format_cell(
			value,
			row,
			column,
			data,
			default_formatter,
			"budget_plan",
			special
		);
	},

	after_datatable_render(datatable) {
		frappe.fms.reports.after_render(datatable);
	},

	onload(report) {
		frappe.fms.reports.add_buttons(report, "Budget vs Utilisation Report");
	},
};
