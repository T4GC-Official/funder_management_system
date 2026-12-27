import frappe

# Records this app used to ship and no longer does. Removing a record's file does not remove
# the record from a site that already has it, so that is done here.
#
# - "Fundraising Dashboard": an early dashboard that nothing in the app links to. The
#   Fundraising Dashboard page replaced it; only System Managers could see its figures.
# - "Test" and "Test Num Card": leftovers from development.
REMOVED_RECORDS = [
	("Dashboard", "Fundraising Dashboard", "Funder Management System"),
	("Dashboard Chart", "Test", "Funder Management System"),
	("Number Card", "Test Num Card", "Donor Acquisition Management"),
]


def execute():
	for doctype, name, module in REMOVED_RECORDS:
		record = frappe.db.get_value(doctype, name, ["is_standard", "module"], as_dict=True)

		# Only the record this app installed: a site's own record with the same name stays.
		if not record or not record.is_standard or record.module != module:
			continue

		frappe.delete_doc(doctype, name, force=True, ignore_permissions=True)
