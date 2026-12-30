// Copyright (c) 2025, Tech4Good Community and contributors
// For license information, please see license.txt


// A website typed without its scheme: a host that ends in a domain of two or more letters, then
// an optional port and path. The server completes it the same way, see with_scheme in
// organisation_details.py.
const BARE_WEB_ADDRESS = /^[a-z0-9-]+(\.[a-z0-9-]+)*\.[a-z]{2,}(:\d+)?([/?#]\S*)?$/i;

function withScheme(address) {
    const typed = (address || "").trim();
    const bare = typed.replace(/^\/\//, "");
    return BARE_WEB_ADDRESS.test(bare) ? `https://${bare}` : typed;
}

frappe.ui.form.on("Organisation Details", {
    // "www.example.org" becomes "https://www.example.org" as the field is left, so the
    // address is not refused for its missing "https://".
    website_url: function(frm) {
        const complete = withScheme(frm.doc.website_url);
        if (complete !== (frm.doc.website_url || "")) {
            // Frappe marked the address as typed. It does not look again at a value that is
            // set from here, so the mark is taken off with it.
            frm.set_value("website_url", complete).then(() => {
                const field = frm.fields_dict.website_url;
                field.df.invalid = false;
                field.set_invalid();
            });
        }
    },

    before_save: function(frm) {
        let pan = frm.doc.pan_card;

        if (pan) {
            let pan_regex = /^[A-Z]{5}[0-9]{4}[A-Z]{1}$/;

            if (!pan_regex.test(pan)) {
                frappe.show_alert({
                    message: __("Invalid PAN Number. Please enter a valid PAN Number in format: ABCDE1234F"),
                    indicator: 'red'
                });

                frm.set_value("pan_card", "");  // Reset invalid PAN
                // prevent from from saving
                frappe.validated = false
                // focus on pan card field
                frm.fields_dict["pan_card"].set_focus();
            }
        }
    }
});
