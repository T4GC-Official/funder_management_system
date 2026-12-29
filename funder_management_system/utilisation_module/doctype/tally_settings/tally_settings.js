// Copyright (c) 2026, Tech4Good Community and contributors
// For license information, please see license.txt

const TALLY = "funder_management_system.tally.";

frappe.ui.form.on("Tally Settings", {
	refresh(frm) {
		frm.add_custom_button(__("Download Donors, Grants and Ledgers"), () => {
			if (is_saved(frm)) {
				window.open(`/api/method/${TALLY}masters.download_masters`);
			}
		});
		show_status(frm);
	},
});

function is_saved(frm) {
	if (frm.is_dirty()) {
		frappe.msgprint(__("Save your changes first."));
		return false;
	}
	return true;
}

function show_status(frm) {
	frappe.call(`${TALLY}expenses.get_feed_status`).then(({ message }) => {
		// The form may have been refreshed again while FMS answered.
		frm.set_intro("");
		frm.remove_custom_button(__("Download Expenses for Tally"));
		if (!message.can_send) {
			return;
		}
		frm.add_custom_button(__("Download Expenses for Tally"), () => {
			if (is_saved(frm)) {
				download_expenses(frm);
			}
		}).addClass("btn-primary");
		if (!message.send_from) {
			frm.set_intro(
				__("No expense goes to Tally yet. Fill in Send Expenses Dated From to start."),
				"orange"
			);
			return;
		}
		const open = message.open_download;
		if (open) {
			frm.set_intro(
				__(
					"A file with {0} voucher(s) was downloaded on {1}. Choose Download Expenses for Tally to say whether Tally imported it.",
					[open.count, frappe.datetime.str_to_user(open.offered_on)]
				),
				"orange"
			);
		} else if (message.waiting) {
			frm.set_intro(
				__("{0} voucher(s) are waiting to go to Tally.", [message.waiting]),
				"blue"
			);
		} else {
			frm.set_intro(__("Tally has every expense from FMS."), "green");
		}
		if (message.without_sub_category) {
			frm.set_intro(
				__("{0} expense(s) have no budget sub-category and cannot be sent.", [
					message.without_sub_category,
				]),
				"red"
			);
		}
	});
}

function describe(download) {
	const lines = [];
	if (download.expenses) {
		lines.push(
			__("{0} expense voucher(s), {1}", [
				download.expenses,
				format_currency(download.expense_amount),
			])
		);
	}
	if (download.reversals) {
		lines.push(
			__("{0} reversal(s) of cancelled expenses, {1}", [
				download.reversals,
				format_currency(download.reversal_amount),
			])
		);
	}
	return lines.map((line) => `<li>${frappe.utils.escape_html(line)}</li>`).join("");
}

function download_expenses(frm) {
	frappe
		.call({ method: `${TALLY}expenses.prepare_expense_file`, freeze: true })
		.then(({ message }) => {
			if (message.open_download) {
				ask_about_download(frm, message.open_download, false);
			} else if (message.download) {
				window.open(
					`/api/method/${TALLY}expenses.download_expenses?batch=${encodeURIComponent(
						message.batch
					)}`
				);
				ask_about_download(
					frm,
					{ batch: message.batch, ...message.download },
					true,
					message.remaining
				);
			} else if (!message.send_from) {
				frappe.msgprint(__("Fill in Send Expenses Dated From first, and save."));
			} else {
				frappe.msgprint(
					__("Tally has every expense from FMS. There is nothing to download.")
				);
			}
			show_status(frm);
		});
}

// Tally cannot tell FMS that it imported a file, so a person says so. Until then FMS gives
// out no further file: the same vouchers imported twice would be doubled in Tally.
function ask_about_download(frm, download, fresh, remaining) {
	const answer = (method, message) =>
		frappe
			.call({
				method: `${TALLY}expenses.${method}`,
				args: { batch: download.batch },
				freeze: true,
			})
			.then(() => {
				dialog.hide();
				frappe.show_alert({ message, indicator: "green" });
				show_status(frm);
			});
	const intro = fresh
		? __("The file is in your downloads folder. It holds:")
		: __(
				"A file was downloaded on {0} and FMS does not know yet what happened to it. It holds:",
				[frappe.datetime.str_to_user(download.offered_on)]
		  );
	const more = remaining
		? `<p>${__("{0} more voucher(s) come in the next file.", [remaining])}</p>`
		: "";
	const dialog = new frappe.ui.Dialog({
		title: __("Expenses for Tally"),
		fields: [
			{
				fieldtype: "HTML",
				options: `<p>${intro}</p><ul>${describe(download)}</ul>${more}
					<p>${__(
						"In Tally, import it under Import > Transactions. The ledgers and cost centres must exist first: import the file from Download Donors, Grants and Ledgers when a grant or a budget sub-category is new."
					)}</p>
					<p>${__(
						"When Tally reports {0} voucher(s) created, choose Tally Imported It. FMS then stops offering them.",
						[download.count]
					)}</p>
					<p>${__(
						"If Tally created only some of them, correct what it reported and import the same file again before you answer. FMS cannot tell which vouchers of a file Tally took. The connector can: it checks each voucher."
					)}</p>`,
			},
		],
		primary_action_label: __("Tally Imported It"),
		primary_action: () => answer("mark_batch_sent", __("Marked as sent to Tally.")),
		secondary_action_label: __("It Was Not Imported"),
		secondary_action: () =>
			answer("discard_batch", __("These vouchers will be in the next file.")),
	});
	dialog.show();
}
