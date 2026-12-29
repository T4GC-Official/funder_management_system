import frappe

# The roles that record expenses. They could already cancel an expense and record it again;
# they may now also amend it: replace it with a corrected copy that keeps the link to it.
ROLES = ("Utilisation Module Full Access", "Fundraising Admin")


def execute():
	"""Give the amend right on Expense Item to the rules of these roles on existing sites.

	The role setup never changes a rule that exists, because it may have been edited in the
	permission manager, so on its own the new right would only reach new sites. A rule from
	which create, submit or cancel was taken away is left as it is: that edit says the role
	should not replace expenses.
	"""
	rules = frappe.get_all(
		"Custom DocPerm",
		filters={
			"parent": "Expense Item",
			"role": ["in", ROLES],
			"permlevel": 0,
			"create": 1,
			"submit": 1,
			"cancel": 1,
			"amend": 0,
		},
		pluck="name",
	)
	for rule in rules:
		frappe.db.set_value("Custom DocPerm", rule, "amend", 1)

	if rules:
		frappe.clear_cache(doctype="Expense Item")
