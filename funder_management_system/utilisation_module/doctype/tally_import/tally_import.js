// Copyright (c) 2026, Tech4Good Community and contributors
// For license information, please see license.txt

const TALLY_IMPORT =
	"funder_management_system.utilisation_module.doctype.tally_import.tally_import";

const CANCELS_EXPENSE = ["Removed in Tally", "Not in Tally"];

frappe.ui.form.on("Tally Import", {
	setup(frm) {
		// The general uploader refuses XML, so this field has its own.
		frm.get_docfield("tally_file").options = {
			method: `${TALLY_IMPORT}.upload_day_book`,
			restrictions: { allowed_file_types: [".xml"] },
			disable_file_browser: true,
			allow_web_link: false,
			allow_take_photo: false,
		};
		frm.set_query("budget_plan", "rows", (doc, cdt, cdn) => ({
			filters: { docstatus: 1, financial_year: locals[cdt][cdn].financial_year },
		}));
		frappe.realtime.on("tally_import_finished", (data) => {
			if (data.name === frm.doc.name) frm.reload_doc();
		});
	},

	refresh(frm) {
		frm.set_df_property("rows", "cannot_add_rows", true);
		frm.set_df_property("rows", "cannot_delete_rows", true);
		frm.get_field("rows").grid.refresh();
		frm.set_intro("");

		if (frm.is_new()) return;
		if (frm.doc.status === "Importing") {
			frm.set_intro(__("The import is running. This page updates when it is done."));
			if (frm.perm[0].write) {
				// Also frees an import whose background job was lost.
				frm.add_custom_button(__("Check Again"), () => {
					call(frm, "check_import");
				});
			}
			return;
		}
		if (!frm.perm[0].write) return;

		if (frm.doc.ready_count) {
			frm.page.set_primary_action(__("Import {0} Ready Row(s)", [frm.doc.ready_count]), () =>
				import_rows(frm)
			);
		}
		if (frm.doc.rows.some((row) => row.status !== "Imported")) {
			frm.add_custom_button(__("Fill Selected Rows"), () => fill_selected_rows(frm));
		}
		if (frm.doc.status !== "Imported") {
			frm.add_custom_button(__("Read File Again"), () =>
				when_saved(frm, () =>
					frappe.confirm(
						__(
							"Rows that are not imported yet are rebuilt from the file. Choices made on them are lost."
						),
						() => call(frm, "read_file_again")
					)
				)
			);
		}
	},
});

function when_saved(frm, action) {
	if (frm.is_dirty()) {
		frappe.msgprint(__("Save your changes first."));
		return;
	}
	action();
}

function call(frm, method, args = {}) {
	return frappe
		.call({
			method: `${TALLY_IMPORT}.${method}`,
			args: { name: frm.doc.name, ...args },
			freeze: true,
		})
		.then(() => frm.reload_doc());
}

function import_rows(frm) {
	when_saved(frm, () => {
		const rows = frm.doc.rows.filter((row) => row.status === "Ready");
		const replaced = rows.filter(
			(row) =>
				["Changed in Tally", ...CANCELS_EXPENSE].includes(row.change_type) &&
				row.previous_expense_item
		).length;
		let message = __("{0} row(s) will be imported as submitted Expense Items.", [
			rows.filter((row) => !CANCELS_EXPENSE.includes(row.change_type)).length,
		]);
		if (replaced) {
			message += " " + __("{0} earlier Expense Item(s) will be cancelled.", [replaced]);
		}
		frappe.confirm(message, () => call(frm, "start_import"));
	});
}

function fill_selected_rows(frm) {
	when_saved(frm, () => {
		const rows = frm
			.get_field("rows")
			.grid.get_selected_children()
			.filter((row) => row.status !== "Imported");
		if (!rows.length) {
			frappe.msgprint(__("Tick the rows you want to fill first."));
			return;
		}

		const same = (field) =>
			rows.every((row) => row[field] === rows[0][field]) ? rows[0][field] : null;
		const dialog = new frappe.ui.Dialog({
			title: __("Fill {0} Row(s)", [rows.length]),
			fields: [
				{
					fieldname: "budget_sub_category",
					fieldtype: "Link",
					options: "Budget Sub-Category",
					label: __("Budget Sub-Category"),
					default: same("budget_sub_category"),
				},
				{
					fieldname: "grant_agreement",
					fieldtype: "Link",
					options: "Grant Agreement",
					label: __("Grant Agreement"),
					default: same("grant_agreement"),
					onchange: () => load_tranches(dialog, dialog.get_value("grant_agreement")),
				},
				{ fieldname: "tranche", fieldtype: "Select", label: __("Tranche") },
				{
					fieldname: "budget_plan",
					fieldtype: "Link",
					options: "Budget Plan",
					label: __("Budget Plan"),
					get_query: () => ({ filters: { docstatus: 1 } }),
				},
				{
					fieldname: "remember",
					fieldtype: "Check",
					label: __("Use this sub-category and grant for these Tally names from now on"),
					default: 1,
				},
			],
			primary_action_label: __("Fill"),
			primary_action(values) {
				const { remember, ...chosen } = values;
				dialog.hide();
				call(frm, "fill_rows", {
					rows: rows.map((row) => row.name),
					values: chosen,
					remember,
				});
			},
		});
		dialog.show();
		load_tranches(dialog, same("grant_agreement"), same("tranche"));
	});
}

function load_tranches(dialog, grant, selected) {
	if (dialog.tranches_of === grant) return;
	dialog.tranches_of = grant;
	if (!grant) {
		dialog.set_df_property("tranche", "options", [""]);
		return;
	}
	frappe
		.call({ method: `${TALLY_IMPORT}.get_tranches`, args: { grant_agreement: grant } })
		.then(({ message }) => {
			dialog.set_df_property("tranche", "options", ["", ...(message || [])]);
			dialog.set_value("tranche", selected || "");
		});
}
