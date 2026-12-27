// Copyright (c) 2026, Tech4Good Community and contributors
// For license information, please see license.txt

frappe.ui.form.on("Tally Settings", {
	refresh(frm) {
		frm.add_custom_button(__("Download Donors and Grants for Tally"), () => {
			if (frm.is_dirty()) {
				frappe.msgprint(__("Save your changes first."));
				return;
			}
			window.open("/api/method/funder_management_system.tally.masters.download_masters");
		});
	},
});
