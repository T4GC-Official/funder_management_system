// Copyright (c) 2025, Tech4Good Community and contributors
// For license information, please see license.txt

frappe.query_reports["Donation vs Utilisation Report"] = {
	filters: [
		{
			fieldname: "donor",
			label: __("Donor"),
			// Not a link to Donor: the report roles may see donors here without being able
			// to open the Donor list. The choices are loaded when the report opens.
			fieldtype: "Autocomplete",
			options: [],
		},
		{
			fieldname: "grant_status",
			label: __("Grant status"),
			fieldtype: "Select",
			options: ["", "Active", "Expired", "Upcoming"],
		},
	],

	formatter(value, row, column, data, default_formatter) {
		const reports = frappe.fms.reports;
		const special = {
			// A tranche that is still awaited has no received amount: a dash, not a zero.
			received_amount: (amount, row_data) =>
				amount == null && row_data && row_data.indent === 2
					? reports.empty_amount_cell()
					: reports.amount_cell(
							default_formatter(amount, row, column, row_data),
							amount,
							row_data
					  ),
		};
		return reports.format_cell(value, row, column, data, default_formatter, "entity", special);
	},

	after_datatable_render(datatable) {
		frappe.fms.reports.after_render(datatable);
	},

	onload(report) {
		frappe.fms.reports.add_buttons(report, "Donation vs Utilisation Report");

		frappe
			.xcall(
				"funder_management_system.engagement_module.report.donation_vs_utilisation_report.donation_vs_utilisation_report.get_donor_options"
			)
			.then((donors) => {
				const filter = report.get_filter("donor");
				if (filter) {
					filter.set_data(donors || []);
				}
			});
	},
};
