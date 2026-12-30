// Copyright (c) 2025, Tech4Good Community and contributors
// For license information, please see license.txt

// A lead's stage, in one colour everywhere: the list, the title of the form and its history.
frappe.provide("frappe.fms");

frappe.fms.LEAD_STAGE_COLOURS = {
	"New Lead": "blue",
	"Warm Lead": "yellow",
	"Hot Lead": "orange",
	"Confirmed Lead": "green",
	"Cold Lead": "gray",
	"Dropped Lead": "red",
};

frappe.fms.lead_stage_colour = (stage) => frappe.fms.LEAD_STAGE_COLOURS[stage] || "gray";

frappe.fms.lead_stage_label = (stage) => {
	const labels = {
		"New Lead": __("New Lead"),
		"Warm Lead": __("Warm Lead"),
		"Hot Lead": __("Hot Lead"),
		"Confirmed Lead": __("Confirmed Lead"),
		"Cold Lead": __("Cold Lead"),
		"Dropped Lead": __("Dropped Lead"),
	};
	return labels[stage] || stage;
};

// On a phone Frappe keeps four fifths of a row for the name, which cuts the stage short.
// Here the stage takes the room it needs and the name has the rest. Frappe loads a doctype's
// stylesheet with its form only, so the list brings this rule itself.
const LEAD_LIST_STYLE = `
@media (max-width: 767px) {
	[data-page-route="List/Organisation Lead/List"] .list-row .level-left {
		flex: 1 1 0;
		min-width: 0;
	}
	[data-page-route="List/Organisation Lead/List"] .list-row .level-right {
		flex: 0 0 auto;
		padding-left: 8px;
	}
}`;

frappe.listview_settings["Organisation Lead"] = {
	// The ID never fitted its column. The stage takes its place, as the status of the row.
	hide_name_column: true,
	add_fields: ["lead_stage"],

	onload() {
		frappe.dom.set_style(LEAD_LIST_STYLE, "fms-lead-list-style");
	},

	get_indicator(doc) {
		if (!doc.lead_stage) return undefined;
		return [
			frappe.fms.lead_stage_label(doc.lead_stage),
			frappe.fms.lead_stage_colour(doc.lead_stage),
			`lead_stage,=,${doc.lead_stage}`,
		];
	},
};
