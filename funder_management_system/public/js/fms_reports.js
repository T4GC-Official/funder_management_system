// Shared behaviour of the three FMS reports: Budget vs Utilisation, Donation vs Utilisation
// and Budget Plan Report.
//
// The reports send plain names and numbers. Everything that is markup (the links, the
// status colours, the percentages and the bold total) is drawn here, so a fix is made once
// for all three and a name is always shown as text, whatever characters it holds.

frappe.provide("frappe.fms.reports");

frappe.fms.reports.NAMES = [
	"Budget vs Utilisation Report",
	"Donation vs Utilisation Report",
	"Budget Plan Report",
];

frappe.fms.reports.STATUS_COLOURS = {
	// Budget Plan
	Draft: "red",
	Submitted: "blue",
	Cancelled: "gray",
	// Grant Agreement
	Active: "green",
	Expired: "gray",
	Upcoming: "blue",
	// Tranche
	"Received - On Time": "green",
	"Received - Delayed": "orange",
	"Pending - On Time": "gray",
	"Pending - Delayed": "red",
};

// The same buttons on every report: the workspace, and a menu of the other two reports.
frappe.fms.reports.add_buttons = function (report, current_report) {
	report.page.add_inner_button(__("Main Workspace"), () => {
		frappe.set_route("app", "main-workspace");
	});

	frappe.fms.reports.NAMES.filter((name) => name !== current_report).forEach((name) => {
		report.page.add_inner_button(
			__(name),
			() => frappe.set_route("query-report", name),
			__("Reports")
		);
	});
};

// Financial years run from April to March and are named like "2026-27".
frappe.fms.reports.current_financial_year = function () {
	const today = frappe.datetime.str_to_obj(frappe.datetime.get_today());
	const start_year = today.getMonth() < 3 ? today.getFullYear() - 1 : today.getFullYear();
	return `${start_year}-${String(start_year + 1).slice(-2)}`;
};

// The first column. A row that stands for a document carries its doctype and name, and
// becomes a link to it for anyone who may open that kind of document. A report role can
// show a donor or a grant to someone who may not open it: they get plain text, not a link
// to a page that refuses them. Every other row is plain text.
frappe.fms.reports.name_cell = function (value, data) {
	let html = frappe.utils.escape_html(value == null ? "" : value);

	if (data && data.link_doctype && data.link_name && frappe.model.can_read(data.link_doctype)) {
		const route = frappe.utils.get_form_link(data.link_doctype, data.link_name);
		html = `<a class="fms-report-link" href="${route}">${html}</a>`;
	}
	if (data && data.is_total_row) {
		return `<b>${html}</b>`;
	}
	if (data && data.indent === 0) {
		return `<span style="font-weight: 500;">${html}</span>`;
	}
	return html;
};

frappe.fms.reports.status_cell = function (value) {
	if (!value) {
		return "";
	}
	const colour = frappe.fms.reports.STATUS_COLOURS[value] || "gray";
	const text = frappe.utils.escape_html(__(value));
	return `<span class="indicator-pill no-indicator-dot ${colour}">${text}</span>`;
};

// Share of a budget that is used. `spent` is the money behind the figure: with no
// percentage but money spent, nothing was budgeted for it.
frappe.fms.reports.percent_cell = function (value, spent, data) {
	let html;
	if (value == null) {
		if (!(spent > 0)) {
			return "";
		}
		html = `<span class="indicator-pill no-indicator-dot red">${__("No budget")}</span>`;
	} else if (value === 0) {
		html = `<span class="text-muted">0%</span>`;
	} else {
		const text = `${format_number(value, null, 2)}%`;
		if (value > 100) {
			html = `<span class="fms-over-budget">${text}</span>`;
		} else if (value >= 90) {
			html = `<span class="fms-near-budget">${text}</span>`;
		} else {
			html = text;
		}
	}
	if (data && data.is_total_row) {
		html = `<b>${html}</b>`;
	}
	return `<div style="text-align: right;">${html}</div>`;
};

// An amount, as Frappe formats it, in red when it is below zero and bold on the total row.
frappe.fms.reports.amount_cell = function (html, value, data) {
	if (value < 0) {
		html = `<div class="fms-over-budget">${html}</div>`;
	}
	if (data && data.is_total_row) {
		html = `<b>${html}</b>`;
	}
	return html;
};

// Draws one cell of a report. `name_field` is the report's first column; `special` maps
// any other column's fieldname to its own drawing. The status and the amounts are handled
// here for all three reports.
frappe.fms.reports.format_cell = function (
	value,
	row,
	column,
	data,
	default_formatter,
	name_field,
	special
) {
	const fieldname = column.fieldname;

	if (fieldname === name_field) {
		return frappe.fms.reports.name_cell(value, data);
	}
	if (special && special[fieldname]) {
		return special[fieldname](value, data);
	}
	if (["status", "docstatus"].includes(fieldname)) {
		return frappe.fms.reports.status_cell(value);
	}

	const html = default_formatter(value, row, column, data);
	if (column.fieldtype === "Currency") {
		return frappe.fms.reports.amount_cell(html, value, data);
	}
	return html;
};

// A cell that has no figure yet, such as the money received on a tranche still awaited.
frappe.fms.reports.empty_amount_cell = function () {
	return `<div class="text-muted" style="text-align: right;">&mdash;</div>`;
};

// Frappe sizes the row-number column a few pixels short, which cuts every number from 10
// up to "1…". This widens it to fit the highest number.
frappe.fms.reports.fit_row_numbers = function (datatable) {
	const column = datatable.datamanager.getColumnById("_rowIndex");
	if (!column) {
		return;
	}
	const digits = String(datatable.datamanager.getRowCount()).length;
	const width = 24 + digits * 9;
	if (width > column.width) {
		datatable.datamanager.updateColumn(column.colIndex, { width });
		datatable.columnmanager.setColumnWidth(column.colIndex);
		datatable.columnmanager.setColumnHeaderWidth(column.colIndex);
	}
};

// The total is an ordinary last row, as in every Frappe report that is a tree, so sorting a
// column would move it in among the rows it adds up. This keeps it last in either direction.
frappe.fms.reports.keep_total_last = function (datatable) {
	const numeric = ["Currency", "Percent", "Float", "Int"];

	datatable.datamanager.getColumns().forEach((column) => {
		column.sortValue = (cell) => {
			const data = frappe.query_report.data && frappe.query_report.data[cell.rowIndex];
			if (data && data.is_total_row) {
				const descending = column.sortOrder === "desc";
				if (numeric.includes(column.fieldtype)) {
					return descending ? -Infinity : Infinity;
				}
				return descending ? "" : "\uffff";
			}
			return cell.content == null ? "" : cell.content;
		};
	});
};

// Run each time a report's table is drawn.
frappe.fms.reports.after_render = function (datatable) {
	frappe.fms.reports.fit_row_numbers(datatable);
	frappe.fms.reports.keep_total_last(datatable);
};

frappe.dom.set_style(
	`
	.fms-report-link, .fms-report-link:hover { color: var(--blue-600, #007be0); }
	.fms-over-budget { color: var(--red-600, #cc2929); font-weight: 600; }
	.fms-near-budget { color: var(--orange-600, #db7706); }
	`,
	"fms-reports-style"
);
