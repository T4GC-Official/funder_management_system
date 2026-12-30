# Copyright (c) 2026, Tech4Good Community and contributors
# For license information, please see license.txt

"""Regression tests for what an expense is booked against when it is added to a
Utilisation Record: its financial year and quarter, its budget line and its balances.

Like ``test_logic_fixes``, every test builds its own records in a far-future financial
year, so the tests do not depend on each other or on data already present on the site.
"""

from unittest.mock import patch

import frappe

from funder_management_system.tests.compat import IntegrationTestCase
from funder_management_system.tests.test_logic_fixes import (
	MoneyFixture,
	expense_items,
	fy_name,
	make_budget_plan,
	make_category,
	make_fy,
	tranche_expenditure,
	ur_rows,
	utilisation_doc,
)
from funder_management_system.utilisation_module.doctype.expense_item.expense_item import (
	amend_expense_item,
	create_utilisation_entries,
	get_carried_fields,
)
from funder_management_system.utilisation_module.doctype.utilisation_record.utilisation_record import (
	UtilisationRecord,
	check_if_child_table_is_updated,
	get_expense_balances,
)

EXTRA_TEST_RECORD_DEPENDENCIES = []
IGNORE_TEST_RECORD_DEPENDENCIES = []


def row_of(urn, expense_item):
	"""The Utilisation Record row that points at an Expense Item."""
	return frappe.get_all(
		"Expense Item Child Table",
		filters={"parent": urn, "expenditure_record_name": expense_item},
		fields=["quarters", "financial_year", "sub_category", "expense_date", "utilised_amount"],
	)[0]


def amend(expense_item, **changes):
	"""Cancel a submitted Expense Item if needed, and submit an amended copy of it."""
	source = frappe.get_doc("Expense Item", expense_item)
	if source.docstatus == 1:
		source.cancel()
	amended = frappe.copy_doc(source)
	amended.amended_from = source.name
	amended.docstatus = 0
	amended.update(changes)
	amended.insert(ignore_permissions=True)
	amended.submit()
	return amended


class TestExpensePeriodAndBudgetLine(IntegrationTestCase):
	"""An expense belongs to the year and quarter of its date, and to a line of its plan."""

	def test_46_year_and_quarter_come_from_the_expense_date(self):
		fx = MoneyFixture()
		other_year = make_fy(fx.start_year + 1)
		quarter_of = {
			f"{fx.start_year}-04-01": "Q1",
			f"{fx.start_year}-06-30": "Q1",
			f"{fx.start_year}-07-01": "Q2",
			f"{fx.start_year}-11-12": "Q3",
			f"{fx.start_year + 1}-01-01": "Q4",
			f"{fx.start_year + 1}-03-31": "Q4",
		}

		# Whatever year and quarter arrive with the row, the date decides.
		ur = utilisation_doc(
			fx,
			[
				{"expense_title": day, "expense_date": day, "financial_year": other_year, "quarters": "Q2"}
				for day in quarter_of
			],
		)
		ur.insert(ignore_permissions=True)

		for row in ur.utilisation_child_table:
			self.assertEqual(row.financial_year, fx.fy, row.expense_title)
			self.assertEqual(row.quarters, quarter_of[row.expense_title], row.expense_title)

		create_utilisation_entries(ur.name)
		booked = frappe.get_all(
			"Expense Item",
			filters={"urn": ur.name, "docstatus": 1},
			fields=["expense_title", "financial_year", "quarters"],
		)
		self.assertEqual(len(booked), len(quarter_of))
		for item in booked:
			self.assertEqual(item.financial_year, fx.fy)
			self.assertEqual(item.quarters, quarter_of[item.expense_title])

	def test_47_a_date_outside_the_year_of_the_budget_plan_is_refused(self):
		fx = MoneyFixture()
		outside = [f"{fx.start_year}-03-31", f"{fx.start_year + 1}-04-01"]

		for day in outside:
			with self.subTest(day=day):
				with self.assertRaises(frappe.ValidationError) as refusal:
					utilisation_doc(fx, [{"expense_date": day}]).insert(ignore_permissions=True)
				message = str(refusal.exception)
				self.assertIn(fx.fy, message)
				self.assertIn(fx.plan.name, message)

		# The first and the last day of the year are inside it.
		inside = [{"expense_date": f"{fx.start_year}-04-01"}, {"expense_date": f"{fx.start_year + 1}-03-31"}]
		utilisation_doc(fx, inside).insert(ignore_permissions=True)

	def test_48_an_expense_needs_a_line_in_a_submitted_budget_plan(self):
		fx = MoneyFixture()
		day = f"{fx.start_year}-05-10"
		# A sub-category of the same category, and a category of its own: neither is in the plan.
		sibling = frappe.get_doc(
			{
				"doctype": "Budget Sub-Category",
				"budget_category": fx.category.name,
				"budget_sub_category": f"Sibling {frappe.generate_hash(length=6)}",
			}
		).insert(ignore_permissions=True)
		other_category, (other_sub,) = make_category()
		draft_plan = make_budget_plan(
			fx.fy, [(fx.category.name, fx.sub_category.name, 10, 10, 10, 10)], submit=False
		)

		refused = [
			{"sub_category": sibling.name},
			{"category": other_category.name, "sub_category": other_sub.name},
			{"category": other_category.name},
			{"budget_plan": draft_plan.name},
			{"budget_plan": None},
		]
		for overrides in refused:
			with self.subTest(overrides=overrides):
				with self.assertRaises(frappe.ValidationError):
					utilisation_doc(fx, [{"expense_date": day, **overrides}]).insert(ignore_permissions=True)

		utilisation_doc(fx, [{"expense_date": day}]).insert(ignore_permissions=True)

	def test_49_older_rows_booked_another_way_do_not_block_the_record(self):
		fx = MoneyFixture()
		day = f"{fx.start_year}-05-10"
		urn = fx.utilise([("Rent", 100), ("Old entry", 40)])
		rent, old = expense_items(urn)

		# Booked before the rules existed: a quarter that does not match the date, a year
		# that is not the plan's, and a sub-category the plan has no line for.
		sibling = frappe.get_doc(
			{
				"doctype": "Budget Sub-Category",
				"budget_category": fx.category.name,
				"budget_sub_category": f"Sibling {frappe.generate_hash(length=6)}",
			}
		).insert(ignore_permissions=True)
		old_values = {
			"quarters": "Q4",
			"financial_year": make_fy(fx.start_year + 1),
			"sub_category": sibling.name,
		}
		frappe.db.set_value("Expense Item", old, old_values)
		frappe.db.set_value(
			"Expense Item Child Table", {"parent": urn, "expenditure_record_name": old}, old_values
		)

		# Another expense can still be added, and the old one keeps what it was booked with.
		ur = frappe.get_doc("Utilisation Record", urn)
		ur.append(
			"utilisation_child_table",
			{
				**utilisation_doc(fx, [{"expense_date": day}]).utilisation_child_table[0].as_dict(),
				"name": None,
			},
		)
		ur.save(ignore_permissions=True)
		create_utilisation_entries(urn)

		kept = row_of(urn, old)
		self.assertEqual(kept.quarters, "Q4")
		self.assertEqual(kept.sub_category, sibling.name)
		self.assertEqual(len(expense_items(urn, docstatus=1)), 3)

		# It can still be cancelled, and amended without touching its date.
		amended = amend(old, utilised_amount=45)
		self.assertEqual(amended.quarters, "Q4")
		self.assertEqual(row_of(urn, amended.name).quarters, "Q4")

	def test_50_an_amended_expense_with_a_new_date_follows_that_date(self):
		fx = MoneyFixture()
		ur = utilisation_doc(fx, [{"expense_title": "Rent", "expense_date": f"{fx.start_year}-05-10"}])
		ur.insert(ignore_permissions=True)
		create_utilisation_entries(ur.name)
		(rent,) = expense_items(ur.name)

		# A new date in the same year moves the expense to that date's quarter.
		moved = amend(rent, expense_date=f"{fx.start_year}-12-05")
		self.assertEqual(moved.quarters, "Q3")
		self.assertEqual(moved.financial_year, fx.fy)
		row = row_of(ur.name, moved.name)
		self.assertEqual(row.quarters, "Q3")
		self.assertEqual(str(row.expense_date), f"{fx.start_year}-12-05")

		# A date in another year would leave the budget plan it is booked against.
		with self.assertRaises(frappe.ValidationError) as refusal:
			amend(moved.name, expense_date=f"{fx.start_year + 1}-04-02")
		self.assertIn(fy_name(fx.start_year + 1), str(refusal.exception))


def receipt_file(label):
	"""A stored private file, as the form leaves one behind after a receipt is uploaded."""
	return (
		frappe.get_doc(
			{
				"doctype": "File",
				"file_name": f"{label}-{frappe.generate_hash(length=8)}.csv",
				"content": "item,amount\nrent,50\n",
				"is_private": 1,
			}
		)
		.insert(ignore_permissions=True)
		.file_url
	)


class TestReceiptNotesAndBalances(IntegrationTestCase):
	"""What travels with an expense, and the figures the form shows while one is typed."""

	def test_51_receipt_and_notes_reach_the_expense_item_and_stay_in_step(self):
		fx = MoneyFixture()
		bill, signed_bill = receipt_file("rent-bill"), receipt_file("rent-bill-signed")
		ur = utilisation_doc(fx, [{"expense_title": "Rent", "receipt": bill, "notes": "April rent"}])
		ur.insert(ignore_permissions=True)
		create_utilisation_entries(ur.name)
		(rent,) = expense_items(ur.name)

		item = frappe.get_doc("Expense Item", rent)
		self.assertEqual(item.receipt, bill)
		self.assertEqual(item.notes, "April rent")

		# A receipt that arrives later is added to the submitted expense, and shows on the record.
		item.receipt = signed_bill
		item.notes = "April rent, signed copy"
		item.save(ignore_permissions=True)

		row = frappe.get_all(
			"Expense Item Child Table",
			filters={"parent": ur.name, "expenditure_record_name": rent},
			fields=["receipt", "notes", "utilisation_status"],
		)[0]
		self.assertEqual(row.receipt, signed_bill)
		self.assertEqual(row.notes, "April rent, signed copy")
		self.assertEqual(row.utilisation_status, "Submitted")

	def test_52_balances_count_submitted_expenses_only(self):
		fx = MoneyFixture()  # tranches of 300; the plan gives the line 250 a quarter
		q1, q3 = f"{fx.start_year}-05-10", f"{fx.start_year}-11-12"

		def balances():
			return get_expense_balances(
				grant_agreement=fx.grant.name,
				tranche="Tranche-1",
				budget_plan=fx.plan.name,
				category=fx.category.name,
				sub_category=fx.sub_category.name,
			)

		start = balances()
		self.assertEqual(start["tranche"]["amount"], 300)
		self.assertEqual(start["tranche"]["spent"], 0)
		self.assertEqual(start["budget_line"]["planned"], {"Q1": 250, "Q2": 250, "Q3": 250, "Q4": 250})
		self.assertEqual(start["budget_line"]["spent"], {"Q1": 0, "Q2": 0, "Q3": 0, "Q4": 0})

		ur = utilisation_doc(
			fx,
			[
				{"expense_title": "Rent", "expense_date": q1, "utilised_amount": 100},
				{"expense_title": "Travel", "expense_date": q3, "utilised_amount": 60},
				{"expense_title": "Audit", "expense_date": q3, "utilised_amount": 15},
			],
		)
		ur.insert(ignore_permissions=True)
		# Added to the record but not submitted yet: not in the figures.
		self.assertEqual(balances()["tranche"]["spent"], 0)

		create_utilisation_entries(ur.name)
		travel = frappe.db.get_value("Expense Item", {"urn": ur.name, "expense_title": "Travel"})
		frappe.get_doc("Expense Item", travel).cancel()

		after = balances()
		self.assertEqual(after["tranche"]["spent"], 115)
		self.assertEqual(after["budget_line"]["spent"], {"Q1": 100, "Q2": 0, "Q3": 15, "Q4": 0})

		# Asked about a tranche or a line that does not exist, it says so with nothing.
		missing = get_expense_balances(
			grant_agreement=fx.grant.name,
			tranche="No Such Tranche",
			budget_plan=fx.plan.name,
			category=fx.category.name,
			sub_category="No Such Line",
		)
		self.assertEqual(missing, {"tranche": None, "budget_line": None})

	def test_53_balances_need_access_to_expenses(self):
		fx = MoneyFixture()
		user = frappe.get_doc(
			{
				"doctype": "User",
				"email": f"fms-{frappe.generate_hash(length=8).lower()}@example.com",
				"first_name": "No Access",
				"send_welcome_email": 0,
			}
		).insert(ignore_permissions=True)

		frappe.set_user(user.name)
		self.addCleanup(frappe.set_user, "Administrator")
		with self.assertRaises(frappe.PermissionError):
			get_expense_balances(grant_agreement=fx.grant.name, tranche="Tranche-1")


class TestCreatingExpensesIsLight(IntegrationTestCase):
	"""Creating expenses saves the Utilisation Record once for each expense, not four times."""

	def test_54_the_record_is_saved_once_for_each_expense(self):
		fx = MoneyFixture()
		ur = utilisation_doc(fx, [{"expense_title": f"Expense {n}", "utilised_amount": 5} for n in range(6)])
		ur.insert(ignore_permissions=True)

		saves = []
		save = UtilisationRecord.save

		def counted_save(self, *args, **kwargs):
			saves.append(self.name)
			return save(self, *args, **kwargs)

		with patch.object(UtilisationRecord, "save", counted_save):
			result = create_utilisation_entries(ur.name)

		self.assertTrue(result["status"])
		self.assertEqual(len(saves), 6)

		# What the extra saves used to keep up to date is still right.
		record = frappe.get_doc("Utilisation Record", ur.name)
		self.assertEqual(record.grand_total, 30)
		self.assertEqual(record.child_table_value_updated, 1)
		self.assertEqual({row.utilisation_status for row in record.utilisation_child_table}, {"Submitted"})

		# The form asks once whether its expenses changed; asking resets the marker without
		# saving the record again.
		with patch.object(UtilisationRecord, "save", counted_save):
			self.assertTrue(check_if_child_table_is_updated(ur.name))
			self.assertFalse(check_if_child_table_is_updated(ur.name))
		self.assertEqual(len(saves), 6)


def user_with_role(role):
	"""A new user who holds one FMS role."""
	user = frappe.get_doc(
		{
			"doctype": "User",
			"email": f"fms-{frappe.generate_hash(length=8).lower()}@example.com",
			"first_name": role,
			"send_welcome_email": 0,
		}
	).insert(ignore_permissions=True)
	user.add_roles(role)
	return user.name


class TestAmendingAnExpense(IntegrationTestCase):
	"""The Utilisation Record corrects an expense in one step: cancel it, copy it, submit the copy."""

	def assert_untouched(self, fx, urn, expense_item):
		self.assertEqual(frappe.db.get_value("Expense Item", expense_item, "docstatus"), 1)
		self.assertEqual(expense_items(urn), [expense_item])
		(row,) = ur_rows(urn)
		self.assertEqual(row.expenditure_record_name, expense_item)
		self.assertEqual(row.utilisation_status, "Submitted")
		self.assertEqual(row.utilised_amount, 100)
		self.assertEqual(frappe.db.get_value("Utilisation Record", urn, "grand_total"), 100)
		self.assertEqual(tranche_expenditure(fx.grant.name), 100)

	def test_55_a_corrected_copy_takes_the_place_of_the_expense(self):
		fx = MoneyFixture()
		urn = fx.utilise([("Rent", 100), ("Travel", 40)])
		rent, travel = expense_items(urn)

		corrected = amend_expense_item(
			rent,
			{
				"utilised_amount": 60,
				"expense_title": "Rent, corrected",
				"notes": "The first amount was wrong",
				# Where the expense is booked is not part of a correction.
				"grant_agreement_tranche": "Tranche-2",
				"urn": "Another Record",
			},
		)
		item = frappe.get_doc("Expense Item", corrected)
		self.assertEqual(item.docstatus, 1)
		self.assertEqual(item.amended_from, rent)
		self.assertEqual(item.utilised_amount, 60)
		self.assertEqual(item.expense_title, "Rent, corrected")
		self.assertEqual(item.notes, "The first amount was wrong")
		self.assertEqual(item.grant_agreement_tranche, "Tranche-1")
		self.assertEqual(item.urn, urn)
		self.assertEqual(frappe.db.get_value("Expense Item", rent, "docstatus"), 2)

		rows = {row.expenditure_record_name: row for row in ur_rows(urn)}
		self.assertEqual(set(rows), {corrected, travel})
		self.assertEqual(rows[corrected].utilisation_status, "Amended")
		self.assertEqual(rows[corrected].utilised_amount, 60)
		self.assertEqual(frappe.db.get_value("Utilisation Record", urn, "grand_total"), 100)
		self.assertEqual(tranche_expenditure(fx.grant.name), 100)

		# The copy can be corrected again, and a cancelled expense is amended as it is. The
		# browser sends the changes as JSON text.
		again = amend_expense_item(corrected, {"utilised_amount": 70})
		frappe.get_doc("Expense Item", travel).cancel()
		travel_again = amend_expense_item(travel, '{"utilised_amount": 30}')

		rows = {row.expenditure_record_name: row for row in ur_rows(urn)}
		self.assertEqual(set(rows), {again, travel_again})
		self.assertEqual({row.utilisation_status for row in rows.values()}, {"Amended"})
		self.assertEqual(frappe.db.get_value("Utilisation Record", urn, "grand_total"), 100)
		self.assertEqual(tranche_expenditure(fx.grant.name), 100)

		# An expense that has its corrected copy is not amended a second time.
		with self.assertRaises(frappe.ValidationError) as refusal:
			amend_expense_item(rent, {"utilised_amount": 1})
		self.assertIn(corrected, str(refusal.exception))

	def test_56_a_refused_correction_leaves_the_expense_as_it_was(self):
		fx = MoneyFixture()
		urn = fx.utilise([("Rent", 100)])
		(rent,) = expense_items(urn)

		refused = [
			{"expense_date": f"{fx.start_year + 1}-04-02"},  # another year than the budget plan
			{"utilised_amount": 0},
			{"expense_title": " "},
		]
		for changes in refused:
			with self.subTest(changes=changes):
				with self.assertRaises(frappe.ValidationError):
					amend_expense_item(rent, changes)
				self.assert_untouched(fx, urn, rent)

	def test_57_amending_needs_the_amend_right(self):
		fx = MoneyFixture()
		urn = fx.utilise([("Rent", 100)])
		(rent,) = expense_items(urn)
		viewer = user_with_role("Utilisation Module View Access")
		recorder = user_with_role("Utilisation Module Full Access")
		self.addCleanup(frappe.set_user, "Administrator")

		frappe.set_user(viewer)
		with self.assertRaises(frappe.PermissionError):
			amend_expense_item(rent, {"utilised_amount": 60})
		frappe.set_user("Administrator")
		self.assert_untouched(fx, urn, rent)

		frappe.set_user(recorder)
		corrected = amend_expense_item(rent, {"utilised_amount": 60})
		frappe.set_user("Administrator")
		(row,) = ur_rows(urn)
		self.assertEqual(row.expenditure_record_name, corrected)
		self.assertEqual(row.utilisation_status, "Amended")
		self.assertEqual(tranche_expenditure(fx.grant.name), 60)


class TestTheFormTakesAddedFields(IntegrationTestCase):
	def test_58_a_field_added_at_the_end_gets_a_section_of_its_own(self):
		"""Customize Form puts a new field after the last one. The last one must not be in the
		column of the balances, where an added field has no card to sit in."""
		fields = frappe.get_doc("DocType", "Utilisation Record").fields
		balances = next(field.idx for field in fields if field.fieldname == "expense_status_help")

		self.assertEqual(fields[-1].fieldtype, "Section Break")
		self.assertGreater(fields[-1].idx, balances)


ROW = "Expense Item Child Table"
ITEM = "Expense Item"
PROGRAMME = "custom_fms_test_programme"
OFFICE = "custom_fms_test_office"
ROW_ONLY = "custom_fms_test_row_only"
ITEM_ONLY = "custom_fms_test_item_only"


def add_field(doctype, fieldname, **properties):
	from frappe.custom.doctype.custom_field.custom_field import create_custom_field

	create_custom_field(
		doctype, {"fieldname": fieldname, "label": fieldname, "fieldtype": "Data", **properties}
	)
	forget_defaults(doctype)


def forget_defaults(doctype):
	"""Frappe keeps the defaults of a doctype for as long as a process runs, and clearing the
	cache of the doctype leaves them. A request starts without them; a run of tests does not,
	so a field added here would miss its default if an earlier test had made such a document."""
	frappe.local.new_doc_templates.pop(doctype, None)


def remove_added_fields():
	"""Adding a field changes the table, which is not rolled back with the test."""
	# What the tests recorded goes first: dropping a column commits whatever is still open.
	frappe.db.rollback()
	fieldnames = (PROGRAMME, OFFICE, ROW_ONLY, ITEM_ONLY)
	for doctype in (ROW, ITEM):
		for name in frappe.get_all(
			"Custom Field", {"dt": doctype, "fieldname": ["in", fieldnames]}, pluck="name"
		):
			frappe.delete_doc("Custom Field", name, force=True)
		for column in set(frappe.db.get_table_columns(doctype)).intersection(fieldnames):
			frappe.db.sql_ddl(f"alter table `tab{doctype}` drop column `{column}`")
		frappe.clear_cache(doctype=doctype)
		forget_defaults(doctype)
	# The fields were committed when their columns were made, so taking them away is too.
	frappe.db.commit()  # nosemgrep


class TestAddedFieldsTravelWithAnExpense(IntegrationTestCase):
	"""A field added through Customize Form to the expense row and to Expense Item, under the
	same name, is carried from the row to the Expense Item and kept in step after that."""

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.addClassCleanup(remove_added_fields)
		for doctype in (ROW, ITEM):
			add_field(doctype, PROGRAMME, allow_on_submit=1)
			add_field(doctype, OFFICE, default="Field office")
		add_field(ROW, ROW_ONLY)
		add_field(ITEM, ITEM_ONLY)

	def record_one(self, **row):
		fx = MoneyFixture()
		ur = utilisation_doc(fx, [{"expense_title": "Books", "utilised_amount": 100, **row}])
		ur.insert(ignore_permissions=True)
		self.assertTrue(create_utilisation_entries(ur.name)["status"])
		(item,) = expense_items(ur.name)
		return ur.name, item

	def row_values(self, urn, expense_item):
		return frappe.db.get_value(
			ROW,
			{"parent": urn, "expenditure_record_name": expense_item},
			[PROGRAMME, OFFICE, ROW_ONLY, "utilisation_status"],
			as_dict=True,
		)

	def test_59_a_field_on_both_goes_from_the_row_to_the_expense_item(self):
		# The site may have added fields of its own, so only these four are looked at.
		carried = set(get_carried_fields())
		self.assertEqual(carried.intersection({PROGRAMME, OFFICE, ROW_ONLY, ITEM_ONLY}), {PROGRAMME, OFFICE})

		urn, item = self.record_one(**{PROGRAMME: "Schools", ROW_ONLY: "Stays on the row"})
		stored = frappe.db.get_value(ITEM, item, [PROGRAMME, OFFICE, ITEM_ONLY], as_dict=True)
		self.assertEqual(stored[PROGRAMME], "Schools")
		# The row had none, so the Expense Item took its own default, and the row shows it.
		self.assertEqual(stored[OFFICE], "Field office")
		self.assertFalse(stored[ITEM_ONLY])

		row = self.row_values(urn, item)
		self.assertEqual(row[PROGRAMME], "Schools")
		self.assertEqual(row[OFFICE], "Field office")
		self.assertEqual(row[ROW_ONLY], "Stays on the row")

	def test_60_the_row_follows_a_change_on_the_submitted_expense_item(self):
		urn, item = self.record_one(**{PROGRAMME: "Schools"})

		doc = frappe.get_doc(ITEM, item)
		doc.set(PROGRAMME, "Health")
		doc.save(ignore_permissions=True)

		row = self.row_values(urn, item)
		self.assertEqual(row[PROGRAMME], "Health")
		self.assertEqual(row.utilisation_status, "Submitted")

	def test_61_a_corrected_copy_keeps_the_added_fields(self):
		urn, item = self.record_one(**{PROGRAMME: "Schools", ROW_ONLY: "Stays on the row"})

		corrected = amend_expense_item(item, {"utilised_amount": 60})
		self.assertEqual(frappe.db.get_value(ITEM, corrected, PROGRAMME), "Schools")

		row = self.row_values(urn, corrected)
		self.assertEqual(row[PROGRAMME], "Schools")
		self.assertEqual(row[ROW_ONLY], "Stays on the row")
		self.assertEqual(row.utilisation_status, "Amended")
