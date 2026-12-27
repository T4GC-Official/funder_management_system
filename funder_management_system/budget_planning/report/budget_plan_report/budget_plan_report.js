// Copyright (c) 2025, Tech4Good Community and contributors
// For license information, please see license.txt

frappe.query_reports["Budget Plan Report"] = {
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
			fieldname: "status",
			label: __("Status"),
			fieldtype: "Select",
			// Left empty, drafts and submitted plans are listed. Cancelled plans are
			// listed only when picked here.
			options: ["", "Draft", "Submitted", "Cancelled"],
		},
	],

	formatter(value, row, column, data, default_formatter) {
		return frappe.fms.reports.format_cell(value, row, column, data, default_formatter, "name");
	},

	after_datatable_render(datatable) {
		frappe.fms.reports.after_render(datatable);
	},

	onload(report) {
		frappe.fms.reports.add_buttons(report, "Budget Plan Report");
	},
};
