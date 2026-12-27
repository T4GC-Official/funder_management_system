# Copyright (c) 2026, Tech4Good Community and contributors
# For license information, please see license.txt

"""End-to-end regression tests for the money, reporting, reminder, user and lead flows.

Every test builds its own records with unique names and a far-future financial year,
so the tests do not depend on each other or on data already present on the site.
"""

import random
from unittest.mock import patch

import frappe
from frappe.utils import add_days, flt, getdate, today

from funder_management_system.tests.compat import IntegrationTestCase
from funder_management_system.utilisation_module.doctype.expense_item.expense_item import (
	ExpenseItem,
	create_utilisation_entries,
	submit_record,
)
from funder_management_system.utils import get_financial_year_dates

EXTRA_TEST_RECORD_DEPENDENCIES = []
IGNORE_TEST_RECORD_DEPENDENCIES = []


def uid():
	return frappe.generate_hash(length=8).upper()


def random_fy_start_year():
	return random.randint(2100, 8900)


def fy_name(start_year):
	return f"{start_year}-{str(start_year + 1)[-2:]}"


def make_fy(start_year):
	name = fy_name(start_year)
	if not frappe.db.exists("Financial Year", name):
		frappe.get_doc(
			{
				"doctype": "Financial Year",
				"financial_year": name,
				"year_start_date": f"{start_year}-04-01",
				"year_end_date": f"{start_year + 1}-03-31",
			}
		).insert(ignore_permissions=True)
	return name


def make_org(name=None):
	name = name or f"Org {uid()}"
	org = frappe.get_doc({"doctype": "Organisation Details", "organisation_name": name}).insert(
		ignore_permissions=True
	)
	return org


def make_lead(org, stage="New Lead", financial_year=None):
	return frappe.get_doc(
		{
			"doctype": "Organisation Lead",
			"organisation_id": org.name,
			"lead_name": org.organisation_name,
			"lead_stage": stage,
			"financial_year_of_reachout": financial_year,
		}
	).insert(ignore_permissions=True)


def make_donor():
	org = make_org()
	lead = make_lead(org)
	donor = frappe.get_doc(
		{"doctype": "Donor", "lead_name": lead.name, "donor_name": org.organisation_name}
	).insert(ignore_permissions=True)
	return donor


def make_grant(donor, start_year, total=1000, tranches=None, **extra):
	"""tranches: list of dicts with tranche_amount and optional due_date / received_on."""
	tranches = tranches if tranches is not None else [{"tranche_amount": 300}, {"tranche_amount": 300}]
	doc = frappe.get_doc(
		{
			"doctype": "Grant Agreement",
			"donor": donor.name,
			"donor_name": donor.donor_name,
			"grant_name": f"Grant {uid()}",
			"grant_agreement_start_date": f"{start_year}-04-01",
			"grant_agreement_end_date": f"{start_year + 1}-03-31",
			"total_number_of_tranches": len(tranches),
			"total_grant_amount": total,
			**extra,
		}
	)
	for i, tranche in enumerate(tranches):
		row = {"tranche_name": f"Tranche-{i + 1}", "due_date": f"{start_year}-06-15"}
		row.update(tranche)
		doc.append("tranche_table", row)
	return doc.insert(ignore_permissions=True)


def make_category(sub_categories=("Sub A",)):
	category = frappe.get_doc({"doctype": "Budget Category", "budget_category": f"Cat {uid()}"}).insert(
		ignore_permissions=True
	)
	subs = []
	for sub in sub_categories:
		subs.append(
			frappe.get_doc(
				{
					"doctype": "Budget Sub-Category",
					"budget_category": category.name,
					"budget_sub_category": f"{sub} {uid()}",
				}
			).insert(ignore_permissions=True)
		)
	return category, subs


def make_budget_plan(financial_year, rows, submit=True):
	"""rows: list of (category, sub_category, q1, q2, q3, q4)."""
	doc = frappe.get_doc(
		{
			"doctype": "Budget Plan",
			"name": f"BP {uid()}",
			"financial_year": financial_year,
			"currency": frappe.defaults.get_global_default("currency") or "INR",
			"budget_breakdown": [
				{
					"budget_category": category,
					"budget_sub_category": sub_category,
					"quarter_1_budget": q1,
					"quarter_2_budget": q2,
					"quarter_3_budget": q3,
					"quarter_4_budget": q4,
				}
				for category, sub_category, q1, q2, q3, q4 in rows
			],
		}
	).insert(ignore_permissions=True)
	if submit:
		doc.submit()
	return doc


def first_day_of(financial_year):
	"""An expense is dated inside the year of its Budget Plan; the first day is in Q1."""
	return get_financial_year_dates(financial_year)[0]


def make_utilisation(grant, plan, category, sub_category, expenses, tranche="Tranche-1", create=True):
	"""expenses: list of (title, amount). Returns the Utilisation Record name."""
	ur = frappe.new_doc("Utilisation Record")
	ur.urn = f"URN-{uid()}"
	for title, amount in expenses:
		ur.append(
			"utilisation_child_table",
			{
				"budget_plan": plan.name,
				"financial_year": plan.financial_year,
				"donor": grant.donor,
				"category": category,
				"sub_category": sub_category,
				"utilised_amount": amount,
				"grant_agreement": grant.name,
				"quarters": "Q1",
				"grant_agreement_tranche": tranche,
				"expense_title": title,
				"expense_date": first_day_of(plan.financial_year),
				"utilisation_status": "New",
			},
		)
	ur.insert(ignore_permissions=True)
	if create:
		create_utilisation_entries(ur.name)
	return ur.name


def expense_items(urn, docstatus=None):
	filters = {"urn": urn}
	if docstatus is not None:
		filters["docstatus"] = docstatus
	return frappe.get_all("Expense Item", filters=filters, pluck="name", order_by="creation asc")


def tranche_expenditure(grant_name, tranche="Tranche-1"):
	return flt(
		frappe.db.get_value(
			"Tranche Details",
			{"parent": grant_name, "tranche_name": tranche},
			"total_tranche_expenditure",
		)
	)


def submitted_total(grant_name, tranche="Tranche-1"):
	return flt(
		frappe.db.sql(
			"""SELECT SUM(utilised_amount) FROM `tabExpense Item`
			WHERE docstatus = 1 AND grant_agreement = %s AND grant_agreement_tranche = %s""",
			(grant_name, tranche),
		)[0][0]
	)


def ur_rows(urn):
	return frappe.get_all(
		"Expense Item Child Table",
		filters={"parent": urn},
		fields=["name", "expenditure_record_name", "utilisation_status", "utilised_amount"],
		order_by="idx asc",
	)


def amend(expense_item_name, new_amount):
	old = frappe.get_doc("Expense Item", expense_item_name)
	new = frappe.copy_doc(old)
	new.amended_from = old.name
	new.docstatus = 0
	new.utilised_amount = new_amount
	new.insert(ignore_permissions=True)
	return new


class MoneyFixture:
	"""Donor + grant (1000, two tranches of 300) + submitted budget plan in a private FY."""

	def __init__(self, total=1000, tranches=None, **grant_extra):
		self.start_year = random_fy_start_year()
		self.fy = make_fy(self.start_year)
		self.donor = make_donor()
		self.grant = make_grant(self.donor, self.start_year, total=total, tranches=tranches, **grant_extra)
		self.category, (self.sub_category,) = make_category()
		self.plan = make_budget_plan(
			self.fy, [(self.category.name, self.sub_category.name, 250, 250, 250, 250)]
		)

	def utilise(self, expenses, tranche="Tranche-1", create=True):
		return make_utilisation(
			self.grant,
			self.plan,
			self.category.name,
			self.sub_category.name,
			expenses,
			tranche=tranche,
			create=create,
		)


class TestExpenseAndGrantUtilisation(IntegrationTestCase):
	"""Findings 1-8 and 26."""

	def assert_tranche_matches_submitted(self, grant_name, tranche="Tranche-1"):
		self.assertEqual(
			tranche_expenditure(grant_name, tranche),
			submitted_total(grant_name, tranche),
			"Tranche expenditure must equal the sum of submitted Expense Items",
		)

	def test_01_saving_with_no_new_rows_reports_already_processed(self):
		fx = MoneyFixture()
		urn = fx.utilise([("Rent", 100)])
		errors_before = frappe.db.count("Error Log", {"method": "Utilisation Creation Error"})

		result = create_utilisation_entries(urn)

		self.assertIsInstance(result, dict, "A second call must return the 'already processed' response")
		self.assertFalse(result["status"])
		self.assertIn("Already Processed", result["message"])
		self.assertEqual(
			frappe.db.count("Error Log", {"method": "Utilisation Creation Error"}),
			errors_before,
			"A save with nothing new to process must not write an Error Log",
		)
		self.assertEqual(len(expense_items(urn)), 1)

	def test_02_failure_part_way_leaves_nothing_half_counted(self):
		fx = MoneyFixture()
		urn = fx.utilise([("Rent", 100), ("FAIL", 40), ("Travel", 60)], create=False)

		def boom(doc):
			if doc.expense_title == "FAIL":
				frappe.throw("Simulated failure on the second expense")

		with patch.object(ExpenseItem, "before_insert", boom, create=True):
			create_utilisation_entries(urn)

		# Whatever was kept must be fully counted; nothing may be submitted-but-uncounted.
		self.assert_tranche_matches_submitted(fx.grant.name)
		submitted = expense_items(urn, docstatus=1)
		linked = [r for r in ur_rows(urn) if r.utilisation_status == "Submitted"]
		self.assertEqual(len(submitted), len(linked))

		# A retry without the failure must process every row exactly once.
		create_utilisation_entries(urn)
		self.assertEqual(len(expense_items(urn, docstatus=1)), 3)
		self.assertEqual(tranche_expenditure(fx.grant.name), 200)
		self.assert_tranche_matches_submitted(fx.grant.name)
		self.assertEqual(flt(frappe.db.get_value("Utilisation Record", urn, "grand_total")), 200)

	def test_03_amended_expense_updates_its_row(self):
		fx = MoneyFixture()
		urn = fx.utilise([("Rent", 100)])
		(original,) = expense_items(urn)

		frappe.get_doc("Expense Item", original).cancel()
		amended = amend(original, 80)
		amended.submit()
		submit_record(amended.name)  # what the form does after a submit

		(row,) = ur_rows(urn)
		self.assertEqual(row.expenditure_record_name, amended.name)
		self.assertEqual(row.utilisation_status, "Amended")
		self.assertEqual(flt(row.utilised_amount), 80)
		self.assertEqual(flt(frappe.db.get_value("Utilisation Record", urn, "grand_total")), 80)
		self.assertEqual(tranche_expenditure(fx.grant.name), 80)

	def test_04_expenditure_is_counted_on_the_server_and_only_once(self):
		fx = MoneyFixture()
		urn = fx.utilise([("Rent", 100), ("Travel", 50)])
		self.assertEqual(tranche_expenditure(fx.grant.name), 150)
		rent, _travel = expense_items(urn)

		frappe.get_doc("Expense Item", rent).cancel()
		self.assertEqual(tranche_expenditure(fx.grant.name), 50)

		# Submitted without the browser (list view, API): must still be counted.
		amended = amend(rent, 70)
		amended.submit()
		self.assertEqual(tranche_expenditure(fx.grant.name), 120)

		# The form's follow-up call, even if replayed, must not count it again.
		submit_record(amended.name)
		submit_record(amended.name)
		self.assertEqual(tranche_expenditure(fx.grant.name), 120)
		self.assert_tranche_matches_submitted(fx.grant.name)

		grant = frappe.get_doc("Grant Agreement", fx.grant.name)
		self.assertEqual(flt(grant.total_grant_amount_utilised), 120)

	def test_05_utilised_percent_uses_total_grant_amount(self):
		fx = MoneyFixture(total=1000, tranches=[{"tranche_amount": 300}, {"tranche_amount": 300}])
		fx.utilise([("Rent", 150)])

		grant = frappe.get_doc("Grant Agreement", fx.grant.name)
		self.assertEqual(flt(grant.total_grant_amount_utilised), 150)
		# 150 of a 1000 grant is 15 %, not 150 / 600 = 25 %.
		self.assertEqual(flt(grant.total_tranche_amount_utilised), 15.0)

		# Saving the agreement itself must give the same figure.
		grant.purpose_of_donation = "re-saved"
		grant.save(ignore_permissions=True)
		self.assertEqual(flt(grant.total_tranche_amount_utilised), 15.0)

	def test_06_grant_agreement_status_follows_the_dates(self):
		donor = make_donor()

		def grant(start, end):
			return frappe.get_doc(
				{
					"doctype": "Grant Agreement",
					"donor": donor.name,
					"donor_name": donor.donor_name,
					"grant_name": f"Grant {uid()}",
					"grant_agreement_start_date": start,
					"grant_agreement_end_date": end,
					"total_number_of_tranches": 1,
					"total_grant_amount": 100,
					"tranche_table": [{"tranche_name": "Tranche-1", "tranche_amount": 100}],
				}
			).insert(ignore_permissions=True)

		expired = grant("2020-01-01", "2020-12-31")
		active = grant(add_days(today(), -10), add_days(today(), 10))
		upcoming = grant(add_days(today(), 5), add_days(today(), 50))
		self.assertEqual(expired.grant_agreement_status, "Expired")
		self.assertEqual(active.grant_agreement_status, "Active")
		self.assertEqual(upcoming.grant_agreement_status, "Upcoming")

		# Time passes: nobody opens the form, the scheduler must age the status.
		frappe.db.set_value(
			"Grant Agreement",
			active.name,
			{
				"grant_agreement_start_date": add_days(today(), -40),
				"grant_agreement_end_date": add_days(today(), -1),
			},
		)
		frappe.db.set_value(
			"Grant Agreement", upcoming.name, "grant_agreement_start_date", add_days(today(), -1)
		)
		from funder_management_system.task.daily import run_grant_agreement_daily

		run_grant_agreement_daily()
		self.assertEqual(
			frappe.db.get_value("Grant Agreement", active.name, "grant_agreement_status"), "Expired"
		)
		self.assertEqual(
			frappe.db.get_value("Grant Agreement", upcoming.name, "grant_agreement_status"), "Active"
		)

	def test_07_tranche_received_without_due_date_counts_as_received(self):
		start_year = random_fy_start_year()
		make_fy(start_year)
		make_fy(start_year + 1)
		grant = make_grant(
			make_donor(),
			start_year,
			total=1000,
			tranches=[
				{"tranche_amount": 100, "due_date": None, "received_on": f"{start_year}-07-01"},
				{
					"tranche_amount": 200,
					"due_date": f"{start_year}-06-15",
					"received_on": f"{start_year}-06-10",
				},
				{
					"tranche_amount": 300,
					"due_date": f"{start_year}-06-15",
					"received_on": f"{start_year}-06-20",
				},
				{"tranche_amount": 150, "due_date": "2020-01-01"},
				{"tranche_amount": 50, "due_date": f"{start_year}-06-15"},
			],
		)
		statuses = [t.tranche_status for t in grant.tranche_table]
		self.assertEqual(
			statuses,
			[
				"Received - On Time",
				"Received - On Time",
				"Received - Delayed",
				"Pending - Delayed",
				"Pending - On Time",
			],
		)
		self.assertEqual(flt(grant.total_tranche_amount_received), 600)

	def test_08_grant_agreement_rules_are_enforced_on_the_server(self):
		donor = make_donor()
		start_year = random_fy_start_year()
		make_fy(start_year)

		with self.assertRaises(frappe.ValidationError):  # tranches add up to more than the grant
			make_grant(donor, start_year, total=1000, tranches=[{"tranche_amount": 700}] * 2)

		with self.assertRaises(frappe.ValidationError):  # end date not after start date
			make_grant(
				donor,
				start_year,
				grant_agreement_start_date=f"{start_year}-04-01",
				grant_agreement_end_date=f"{start_year}-04-01",
			)

		with self.assertRaises(frappe.ValidationError):  # zero grant amount
			make_grant(donor, start_year, total=0, tranches=[{"tranche_amount": 0}])

	def test_08c_legacy_agreement_breaking_the_rules_still_records_expenses(self):
		fx = MoneyFixture()
		# An agreement saved before the rules existed: tranches exceed the grant amount.
		frappe.db.set_value("Grant Agreement", fx.grant.name, "total_grant_amount", 100)

		urn = fx.utilise([("Rent", 50)])

		self.assertEqual(len(expense_items(urn, docstatus=1)), 1)
		self.assertEqual(tranche_expenditure(fx.grant.name), 50)
		self.assert_tranche_matches_submitted(fx.grant.name)

	def test_26_deleting_an_expense_refreshes_the_open_utilisation_record(self):
		fx = MoneyFixture()
		urn = fx.utilise([("Rent", 100)])
		(name,) = expense_items(urn)
		frappe.get_doc("Expense Item", name).cancel()

		with patch("frappe.publish_realtime") as publish:
			frappe.delete_doc("Expense Item", name, ignore_permissions=True)

		reloads = [c for c in publish.call_args_list if c.kwargs.get("event") == "reload_utilisation"]
		self.assertTrue(reloads, "Deleting an expense must tell open forms to reload")
		self.assertEqual(reloads[-1].kwargs["message"], {"utilisation": urn})
		self.assertEqual(ur_rows(urn), [])

	def test_e2e_tranche_expenditure_always_equals_submitted_expenses(self):
		"""Create, cancel, amend, submit and delete: the totals stay in step at every stage."""
		fx = MoneyFixture()
		urn = fx.utilise([("Rent", 100), ("Travel", 50), ("Food", 25)])
		self.assertEqual(tranche_expenditure(fx.grant.name), 175)
		self.assert_tranche_matches_submitted(fx.grant.name)
		rent, travel, food = expense_items(urn)

		frappe.get_doc("Expense Item", rent).cancel()
		self.assertEqual(tranche_expenditure(fx.grant.name), 75)
		self.assert_tranche_matches_submitted(fx.grant.name)

		amended = amend(rent, 90)
		self.assert_tranche_matches_submitted(fx.grant.name)  # a draft counts for nothing
		amended.submit()
		submit_record(amended.name)
		self.assertEqual(tranche_expenditure(fx.grant.name), 165)
		self.assert_tranche_matches_submitted(fx.grant.name)

		frappe.get_doc("Expense Item", travel).cancel()
		frappe.delete_doc("Expense Item", travel, ignore_permissions=True)
		self.assertEqual(tranche_expenditure(fx.grant.name), 115)
		self.assert_tranche_matches_submitted(fx.grant.name)

		# A second record against the other tranche does not disturb the first.
		fx.utilise([("Audit", 40)], tranche="Tranche-2")
		self.assertEqual(tranche_expenditure(fx.grant.name, "Tranche-2"), 40)
		self.assertEqual(tranche_expenditure(fx.grant.name), 115)

		ur = frappe.get_doc("Utilisation Record", urn)
		self.assertEqual(flt(ur.grand_total), 115)
		self.assertEqual(
			sorted((r.utilisation_status, flt(r.utilised_amount)) for r in ur.utilisation_child_table),
			[("Amended", 90.0), ("Submitted", 25.0)],
		)
		grant = frappe.get_doc("Grant Agreement", fx.grant.name)
		self.assertEqual(flt(grant.total_grant_amount_utilised), 155)
		self.assertEqual(flt(grant.total_tranche_amount_utilised), 15.5)
		self.assertTrue(food)


def utilisation_doc(fx, rows, tranche="Tranche-1"):
	"""An unsaved Utilisation Record. rows: dicts that override the default expense row."""
	ur = frappe.new_doc("Utilisation Record")
	ur.urn = f"URN-{uid()}"
	for overrides in rows:
		row = {
			"budget_plan": fx.plan.name,
			"financial_year": fx.plan.financial_year,
			"donor": fx.grant.donor,
			"category": fx.category.name,
			"sub_category": fx.sub_category.name,
			"utilised_amount": 10,
			"grant_agreement": fx.grant.name,
			"quarters": "Q1",
			"grant_agreement_tranche": tranche,
			"expense_title": "Expense",
			"expense_date": first_day_of(fx.plan.financial_year),
			"utilisation_status": "New",
		}
		row.update(overrides)
		ur.append("utilisation_child_table", row)
	return ur


class TestUtilisationRecording(IntegrationTestCase):
	"""What may be added to a Utilisation Record, and what may be removed from it."""

	def test_28_an_expense_needs_a_title_a_date_and_an_amount_above_zero(self):
		fx = MoneyFixture()
		incomplete = [
			{"expense_title": ""},
			{"expense_title": "   "},
			{"expense_date": None},
			{"utilised_amount": 0},
			{"utilised_amount": -50},
		]

		for overrides in incomplete:
			with self.subTest(overrides=overrides):
				with self.assertRaises(frappe.ValidationError):
					utilisation_doc(fx, [overrides]).insert(ignore_permissions=True)

		self.assertEqual(frappe.db.count("Expense Item", {"grant_agreement": fx.grant.name}), 0)
		self.assertEqual(tranche_expenditure(fx.grant.name), 0)

	def test_29_expense_item_rules_hold_without_the_utilisation_record(self):
		fx = MoneyFixture()
		urn = fx.utilise([("Rent", 100)])
		(original,) = expense_items(urn)
		frappe.get_doc("Expense Item", original).cancel()

		# An amended copy is edited on the Expense Item form, not on the Utilisation Record.
		with self.assertRaises(frappe.ValidationError):
			amend(original, -5)
		with self.assertRaises(frappe.ValidationError):
			amend(original, 0)

		self.assertEqual(tranche_expenditure(fx.grant.name), 0)

	def test_30_older_incomplete_rows_do_not_block_other_expenses(self):
		fx = MoneyFixture()
		urn = fx.utilise([("Rent", 100), ("Old entry", 40)])
		rent, old = expense_items(urn)

		# Records saved before the rules existed: a submitted expense with no title and a
		# negative amount, and a row that was never turned into an Expense Item.
		frappe.db.set_value("Expense Item", old, {"expense_title": "", "utilised_amount": -40})
		frappe.db.set_value(
			"Expense Item Child Table",
			{"parent": urn, "expenditure_record_name": old},
			{"expense_title": "", "utilised_amount": -40},
		)
		stuck = frappe.get_doc(
			{
				"doctype": "Expense Item Child Table",
				"parent": urn,
				"parenttype": "Utilisation Record",
				"parentfield": "utilisation_child_table",
				"idx": 3,
				"utilisation_status": "New",
				"utilised_amount": -5,
			}
		)
		stuck.db_insert()

		# Cancelling saves the whole Utilisation Record again; the old rows must not stop it.
		frappe.get_doc("Expense Item", rent).cancel()
		frappe.get_doc("Expense Item", old).cancel()

		self.assertEqual(expense_items(urn, docstatus=1), [])
		self.assertEqual(tranche_expenditure(fx.grant.name), 0)
		self.assertEqual(len(ur_rows(urn)), 3)

	def test_31_a_failed_row_is_named_and_can_be_removed(self):
		fx = MoneyFixture()
		ur = utilisation_doc(
			fx,
			[
				{"expense_title": "Good one", "utilised_amount": 30},
				{"expense_title": "Bad tranche", "grant_agreement_tranche": "No Such Tranche"},
				{"expense_title": "Good two", "utilised_amount": 20},
			],
		)
		ur.insert(ignore_permissions=True)

		frappe.clear_messages()
		result = create_utilisation_entries(ur.name)

		self.assertFalse(result["status"])
		shown = frappe.get_message_log()[-1]
		message = shown if isinstance(shown, str) else shown.get("message", "")
		self.assertIn("row 2", message)
		self.assertIn("Bad tranche", message)
		self.assertEqual([r.utilisation_status for r in ur_rows(ur.name)], ["New", "New", "New"])
		self.assertEqual(expense_items(ur.name), [])

		# The row that cannot be processed was never submitted, so it can be taken out.
		ur.reload()
		ur.set("utilisation_child_table", [r for r in ur.utilisation_child_table if r.idx != 2])
		ur.save()
		result = create_utilisation_entries(ur.name)

		self.assertTrue(result["status"])
		self.assertEqual(len(expense_items(ur.name, docstatus=1)), 2)
		self.assertEqual(tranche_expenditure(fx.grant.name), 50)

	def test_32_a_row_with_an_expense_item_stays_on_the_record(self):
		fx = MoneyFixture()
		urn = fx.utilise([("Rent", 100), ("Travel", 60)])
		rent, travel = expense_items(urn)

		def save_without(expense_item):
			ur = frappe.get_doc("Utilisation Record", urn)
			ur.set(
				"utilisation_child_table",
				[r for r in ur.utilisation_child_table if r.expenditure_record_name != expense_item],
			)
			ur.save()

		# Submitted: the money is counted, so the row cannot go.
		with self.assertRaises(frappe.ValidationError):
			save_without(rent)

		# Unlinking the row instead of deleting it must not be a way round the rule.
		ur = frappe.get_doc("Utilisation Record", urn)
		ur.utilisation_child_table[0].expenditure_record_name = None
		with self.assertRaises(frappe.ValidationError):
			ur.save()

		# Emptying the table, as the grid's "Delete All" does, is refused as well.
		ur.reload()
		ur.set("utilisation_child_table", [])
		with self.assertRaises(frappe.ValidationError):
			ur.save()

		# Cancelled: the Expense Item still exists, so its row stays as the history of it.
		frappe.get_doc("Expense Item", rent).cancel()
		with self.assertRaises(frappe.ValidationError):
			save_without(rent)

		self.assertEqual(
			[(r.expenditure_record_name, r.utilisation_status) for r in ur_rows(urn)],
			[(rent, "Cancelled"), (travel, "Submitted")],
		)
		self.assertEqual(tranche_expenditure(fx.grant.name), 60)

		# The row goes only together with its Expense Item.
		frappe.delete_doc("Expense Item", rent)

		self.assertEqual([r.expenditure_record_name for r in ur_rows(urn)], [travel])
		self.assertEqual(tranche_expenditure(fx.grant.name), 60)

	def test_33_an_amended_expense_takes_over_the_row_of_the_one_it_replaces(self):
		fx = MoneyFixture()
		urn = fx.utilise([("Rent", 100)])
		(original,) = expense_items(urn)
		frappe.get_doc("Expense Item", original).cancel()

		amended = amend(original, 80)
		amended.submit()

		self.assertEqual(
			[(r.expenditure_record_name, r.utilisation_status, r.utilised_amount) for r in ur_rows(urn)],
			[(amended.name, "Amended", 80)],
		)
		self.assertEqual(tranche_expenditure(fx.grant.name), 80)


class TestDashboardsAndReports(IntegrationTestCase):
	"""Findings 9-15."""

	def test_09_planned_vs_utilised_is_not_multiplied_by_expense_count(self):
		from funder_management_system.budget_planning.page.cashflow_dashboard.cashflow_dashboard import (
			get_budget_level_utilisation,
		)

		fx = MoneyFixture()  # yearly budget 1000
		urn = fx.utilise([("A", 100), ("B", 100), ("C", 100), ("D", 40)])
		frappe.get_doc("Expense Item", expense_items(urn)[-1]).cancel()

		chart = get_budget_level_utilisation([fx.fy])

		self.assertEqual(chart["labels"], [fx.fy])
		planned, utilised = (dataset["values"][0] for dataset in chart["datasets"])
		self.assertEqual(flt(planned), 1000)
		self.assertEqual(flt(utilised), 300)

	def test_10_category_allocation_sums_every_plan(self):
		from funder_management_system.budget_planning.page.cashflow_dashboard.cashflow_dashboard import (
			get_budget_category_wise_utilisation,
		)

		fx = MoneyFixture()  # plan A allocates 1000 to the category
		plan_b = make_budget_plan(fx.fy, [(fx.category.name, fx.sub_category.name, 150, 150, 150, 150)])
		fx.utilise([("A", 50)])
		make_utilisation(fx.grant, plan_b, fx.category.name, fx.sub_category.name, [("B", 70)])

		chart = get_budget_category_wise_utilisation([fx.fy])

		self.assertEqual(chart["labels"], [fx.category.name])
		allocated, utilised = (dataset["values"][0] for dataset in chart["datasets"])
		self.assertEqual(flt(allocated), 1600)
		self.assertEqual(flt(utilised), 120)

	def test_11_donor_with_several_agreements_is_summed(self):
		from funder_management_system.funder_management_system.page.fundraising_dashboard.fundraising_dashboard import (
			get_funds_received_vs_utilised,
		)

		start_year = random_fy_start_year()
		fy = make_fy(start_year)
		donor = make_donor()
		received = {"due_date": f"{start_year}-06-15", "received_on": f"{start_year}-06-10"}
		make_grant(
			donor,
			start_year,
			total=1000,
			tranches=[{"tranche_amount": 300, **received}],
			total_tranche_amount_received=300,
		)
		make_grant(
			donor,
			start_year,
			total=1000,
			tranches=[{"tranche_amount": 500, **received}],
			total_tranche_amount_received=500,
		)

		chart = get_funds_received_vs_utilised([fy])

		self.assertEqual(chart["labels"], [donor.name])
		self.assertEqual(flt(chart["datasets"][0]["values"][0]), 800)

	def test_12_funds_are_attributed_to_the_year_they_were_received(self):
		from funder_management_system.funder_management_system.page.fundraising_dashboard.fundraising_dashboard import (
			get_total_funds_raised,
		)

		start_year = random_fy_start_year()
		fy_due, fy_received = make_fy(start_year), make_fy(start_year + 1)
		grant = make_grant(
			make_donor(),
			start_year,
			total=1000,
			grant_agreement_end_date=f"{start_year + 2}-03-31",
			tranches=[
				# due in March (one year), actually received in May (the next year)
				{
					"tranche_amount": 400,
					"due_date": f"{start_year + 1}-03-15",
					"received_on": f"{start_year + 1}-05-10",
				},
				{"tranche_amount": 100, "due_date": f"{start_year}-09-01"},
			],
		)

		received, pending = grant.tranche_table
		self.assertEqual(received.tranche_financial_year, fy_received)
		self.assertEqual(pending.tranche_financial_year, fy_due)
		self.assertIn("400", get_total_funds_raised([fy_received])["value"])
		self.assertNotIn("400", get_total_funds_raised([fy_due])["value"])

	def test_13_financial_years_always_have_dates(self):
		from funder_management_system.funder_management_system.doctype.financial_year.financial_year import (
			save_financial_year,
		)
		from funder_management_system.utils import get_fy_date_ranges_from_doctype

		start_year = random_fy_start_year()
		name = fy_name(start_year)

		self.assertEqual(save_financial_year(name), name)
		fy = frappe.get_doc("Financial Year", name)
		self.assertEqual(getdate(fy.year_start_date), getdate(f"{start_year}-04-01"))
		self.assertEqual(getdate(fy.year_end_date), getdate(f"{start_year + 1}-03-31"))

		# A cleared tranche date sends no year at all: that must not raise.
		self.assertIsNone(save_financial_year(None))

		# Years created before the fix have no dates; the dashboards still need a range.
		frappe.db.set_value("Financial Year", name, {"year_start_date": None, "year_end_date": None})
		((start, end),) = get_fy_date_ranges_from_doctype([name])
		self.assertEqual(getdate(start), getdate(f"{start_year}-04-01"))
		self.assertEqual(getdate(end), getdate(f"{start_year + 1}-03-31"))

	def test_14_budget_vs_utilisation_shows_unspent_budgets(self):
		from funder_management_system.utilisation_module.report.budget_vs_utilisation_report.budget_vs_utilisation_report import (
			execute,
		)

		start_year = random_fy_start_year()
		fy = make_fy(start_year)
		category, (sub_a, sub_b) = make_category(("Sub A", "Sub B"))
		# sub_a is budgeted on two lines (100 + 300), sub_b on one (200); nothing is spent.
		plan = make_budget_plan(
			fy,
			[
				(category.name, sub_a.name, 100, 0, 0, 0),
				(category.name, sub_a.name, 0, 300, 0, 0),
				(category.name, sub_b.name, 0, 0, 200, 0),
			],
		)

		_columns, data = execute()

		start = next(
			(i for i, row in enumerate(data) if row["indent"] == 0 and row["budget_plan"] == plan.name),
			None,
		)
		self.assertIsNotNone(start, "A submitted plan with no expenses must still be listed")
		rows = [data[start]]
		for row in data[start + 1 :]:
			if row["indent"] == 0:
				break
			rows.append(row)

		self.assertEqual(flt(rows[0]["allocated_amount"]), 600)
		self.assertEqual(flt(rows[0]["utilised_amount"]), 0)
		by_label = {row["budget_plan"]: row for row in rows[1:]}
		self.assertEqual(flt(by_label[category.name]["allocated_amount"]), 600)
		self.assertEqual(flt(by_label[sub_a.name]["allocated_amount"]), 400)
		self.assertEqual(flt(by_label[sub_b.name]["allocated_amount"]), 200)

	def test_15_available_amount_is_received_minus_utilised(self):
		from funder_management_system.engagement_module.report.donation_vs_utilisation_report.donation_vs_utilisation_report import (
			get_data,
		)

		fx = MoneyFixture(
			total=1000,
			tranches=[
				{"tranche_amount": 300, "received_on": "2020-01-01", "due_date": "2020-01-01"},
				{"tranche_amount": 300},
			],
			total_tranche_amount_received=300,
		)
		fx.utilise([("Rent", 100)])

		data = get_data()

		start = next(i for i, row in enumerate(data) if fx.donor.donor_name in row["entity"])
		donor_row, grant_row, tranche_1, tranche_2 = data[start : start + 4]
		self.assertEqual(flt(donor_row["available_amount"]), 200)
		self.assertEqual(flt(grant_row["available_amount"]), 200)
		self.assertEqual(flt(tranche_1["available_amount"]), 200)
		self.assertEqual(flt(tranche_2["available_amount"]), 0)
		# Nothing received and nothing spent is not "over-utilised".
		self.assertIn("green", tranche_2["over_utilised"])


class TestReminders(IntegrationTestCase):
	"""Findings 16-19."""

	def make_document_list(self, **row):
		checklist = frappe.get_doc({"doctype": "Compliance Checklist", "compliance_name": f"Doc {uid()}"})
		checklist.insert(ignore_permissions=True)
		doc = frappe.get_doc(
			{
				"doctype": "Document List",
				"list_name": f"List {uid()}",
				"organisation_docs": [{"document_name": checklist.name, **row}],
			}
		).insert(ignore_permissions=True)
		return doc

	def make_donor_with_item(self, frequency, next_reminder_date):
		master = frappe.get_doc(
			{"doctype": "Engagement Checklist Master", "checklist_item": f"Item {uid()}"}
		).insert(ignore_permissions=True)
		donor = make_donor()
		donor.append("engagement_checklist_table", {"item": master.name, "item_frequency": frequency})
		donor.save(ignore_permissions=True)
		row = donor.engagement_checklist_table[0]
		frappe.db.set_value("Engagement Checklist", row.name, "next_reminder_date", next_reminder_date)
		return donor, row.name

	def donor_notifications(self, donor):
		return frappe.db.count("Notification Log", {"document_type": "Donor", "document_name": donor.name})

	def test_16_document_reminder_is_sent_once_a_day(self):
		from funder_management_system.organisation_tools.doctype.organisation_toolkit.organisation_toolkit import (
			send_reminder_for_documents,
		)

		toolkit_job = "funder_management_system.task.daily.organisation_toolkit_daily"
		events = frappe.get_hooks("scheduler_events")
		self.assertNotIn(toolkit_job, events.get("all", []))
		self.assertIn(toolkit_job, events.get("daily", []))

		doc = self.make_document_list(notification_trigger_date=today())
		filters = {"document_type": "Document List", "document_name": doc.name}

		send_reminder_for_documents()
		send_reminder_for_documents()
		send_reminder_for_documents()

		self.assertEqual(frappe.db.count("Notification Log", filters), 1)

	def test_17_notification_date_is_calculated_from_the_renewal_date(self):
		# "Notify me before" is hidden on the form, so this covers imports and API calls.
		doc = self.make_document_list(renewal_date=add_days(today(), 10), notify_me_before=10)
		self.assertEqual(getdate(doc.organisation_docs[0].notification_trigger_date), getdate(today()))

		doc.organisation_docs[0].notify_me_before = 3
		doc.save(ignore_permissions=True)
		self.assertEqual(
			getdate(doc.organisation_docs[0].notification_trigger_date), getdate(add_days(today(), 7))
		)

		# With no lead time, a reminder date typed in by hand is kept.
		manual = self.make_document_list(
			renewal_date=add_days(today(), 10), notification_trigger_date=add_days(today(), 2)
		)
		self.assertEqual(
			getdate(manual.organisation_docs[0].notification_trigger_date), getdate(add_days(today(), 2))
		)

	def test_18_a_missed_day_does_not_end_the_reminder(self):
		from funder_management_system.engagement_module.doctype.donor.donor import (
			send_engagement_checklist_item_reminders,
		)

		donor, row = self.make_donor_with_item("Monthly", add_days(today(), -3))

		send_engagement_checklist_item_reminders()

		self.assertEqual(self.donor_notifications(donor), 1)
		self.assertEqual(
			getdate(frappe.db.get_value("Engagement Checklist", row, "next_reminder_date")),
			getdate(add_days(today(), 30)),
		)
		send_engagement_checklist_item_reminders()
		self.assertEqual(self.donor_notifications(donor), 1)

	def test_19_blank_frequency_reminds_once_not_daily(self):
		from funder_management_system.engagement_module.doctype.donor.donor import (
			send_engagement_checklist_item_reminders,
		)

		donor, row = self.make_donor_with_item("", today())

		send_engagement_checklist_item_reminders()

		self.assertEqual(self.donor_notifications(donor), 1)
		self.assertIsNone(frappe.db.get_value("Engagement Checklist", row, "next_reminder_date"))


class TestUsersPermissionsAndLeads(IntegrationTestCase):
	"""Findings 20-24."""

	created_users: list = []

	@classmethod
	def setUpClass(cls):
		# Registered first, so it runs last: after the rollback of everything else.
		cls.addClassCleanup(cls.remove_created_users)
		super().setUpClass()

	@classmethod
	def remove_created_users(cls):
		"""Some of the code under test commits, which would leave the test users behind.

		Left-over users count towards the site's user cap, so they are removed for good.
		"""
		for name in cls.created_users:
			if frappe.db.exists("User", name):
				frappe.delete_doc("User", name, force=True, ignore_permissions=True)
		cls.created_users.clear()
		frappe.db.commit()

	def setUp(self):
		super().setUp()
		# Room to create users whatever the site already holds. test_20 sets its own cap.
		original = frappe.local.conf.get("max_users")
		frappe.local.conf["max_users"] = self.enabled_users() + 100
		self.addCleanup(self.set_user_cap, original)

	@staticmethod
	def set_user_cap(value):
		if value is None:
			frappe.local.conf.pop("max_users", None)
		else:
			frappe.local.conf["max_users"] = value

	def make_user(self, enabled=1, roles=()):
		email = f"fms-{uid().lower()}@example.com"
		self.created_users.append(email)
		user = frappe.get_doc(
			{
				"doctype": "User",
				"email": email,
				"first_name": "FMS Test",
				"send_welcome_email": 0,
				"enabled": enabled,
			}
		).insert(ignore_permissions=True)
		if roles:
			user.add_roles(*roles)
		return user

	def enabled_users(self):
		return frappe.db.count("User", {"enabled": 1, "name": ["not in", ["Administrator", "Guest"]]})

	def test_20_user_cap_cannot_be_bypassed_and_never_locks_you_out(self):
		active = self.make_user(enabled=1)
		dormant = self.make_user(enabled=0)
		original = frappe.local.conf.get("max_users")
		frappe.local.conf["max_users"] = self.enabled_users()  # the site is exactly at its cap
		try:
			dormant.reload()
			dormant.enabled = 1
			with self.assertRaises(frappe.ValidationError):
				dormant.save(ignore_permissions=True)

			with self.assertRaises(frappe.ValidationError):
				self.make_user(enabled=1)

			# Editing a user that is already enabled is still fine at the cap.
			active.reload()
			active.first_name = "Renamed"
			active.save(ignore_permissions=True)

			# The site is somehow over the cap: disabling a user must be allowed.
			frappe.db.set_value("User", dormant.name, "enabled", 1)
			active.reload()
			active.enabled = 0
			active.save(ignore_permissions=True)
			self.assertEqual(frappe.db.get_value("User", active.name, "enabled"), 0)
		finally:
			self.set_user_cap(original)

	def test_21_migrate_keeps_web_forms_and_admin_settings(self):
		from funder_management_system.utils import delete_web_from, update_settings

		form = frappe.get_doc(
			{
				"doctype": "Web Form",
				"title": f"Volunteer signup {uid()}",
				"doc_type": "ToDo",
				"module": "Funder Management System",
				"is_standard": 0,
				"web_form_fields": [
					{"fieldname": "description", "fieldtype": "Text", "label": "Description"}
				],
			}
		).insert(ignore_permissions=True)

		delete_web_from()
		self.assertTrue(frappe.db.exists("Web Form", form.name), "A site's own web form must survive")

		update_settings()  # the app's defaults are applied
		frappe.db.set_single_value("System Settings", "session_expiry", "10:00")
		frappe.db.set_single_value("System Settings", "max_file_size", 25)
		update_settings()  # the next migrate
		self.assertEqual(frappe.db.get_single_value("System Settings", "session_expiry"), "10:00")
		self.assertEqual(frappe.db.get_single_value("System Settings", "max_file_size"), 25)

	def test_22_migrate_does_not_undo_permission_edits(self):
		from funder_management_system.setup_module_role_permissions import setup_module_specific_roles

		rule = {"parent": "Organisation Lead", "role": "Donor Acquisition Full Access", "permlevel": 0}
		name = frappe.db.get_value("Custom DocPerm", rule, "name")
		self.assertTrue(name)
		frappe.db.set_value("Custom DocPerm", name, "delete", 0)  # an admin narrows the rule

		setup_module_specific_roles()  # the next migrate

		rows = frappe.get_all("Custom DocPerm", filters=rule, fields=["name", "delete"])
		self.assertEqual(len(rows), 1, "Migrate must not add a second rule beside the edited one")
		self.assertEqual(rows[0]["delete"], 0)

		# On first setup, flags listed separately for the same rule end up on one rule.
		user_rule = {"parent": "User", "role": "Fundraising Admin", "permlevel": 0}
		frappe.db.delete("Custom DocPerm", user_rule)
		setup_module_specific_roles()
		rows = frappe.get_all("Custom DocPerm", filters=user_rule, fields=["read", "write", "select"])
		self.assertEqual(len(rows), 1)
		self.assertEqual((rows[0]["read"], rows[0]["write"], rows[0]["select"]), (1, 1, 1))

	def test_55_first_setup_reaches_every_fundraising_admin_rule(self):
		from funder_management_system.setup_module_role_permissions import setup_module_specific_roles

		# A new site: the Fundraising Admin has no rules yet.
		frappe.db.delete("Custom DocPerm", {"role": "Fundraising Admin"})
		with patch("frappe.log_error") as log_error:
			setup_module_specific_roles()
		self.assertEqual(log_error.call_args_list, [], "The role setup must not stop part way")

		def rule(doctype, *flags):
			rows = frappe.get_all(
				"Custom DocPerm",
				filters={"parent": doctype, "role": "Fundraising Admin", "permlevel": 0},
				fields=list(flags),
			)
			self.assertEqual(len(rows), 1, doctype)
			return tuple(rows[0][flag] for flag in flags)

		self.assertEqual(rule("Grant Agreement", "select", "read"), (1, 1))
		# These are listed after the Grant Agreement entry, so they depend on it being valid.
		for doctype in ("Budget Category", "Budget Sub-Category", "Engagement Checklist Master"):
			self.assertEqual(rule(doctype, "report", "share", "email"), (1, 1, 1), doctype)

	def test_23_permission_manager_is_limited_on_the_server(self):
		from funder_management_system.funder_management_system.page.fms_permission_manag import (
			fms_permission_manag as manager,
		)

		admin = self.make_user(roles=("Fundraising Admin",))
		before = frappe.db.count("Custom DocPerm", {"role": "System Manager"})
		frappe.set_user(admin.name)
		try:
			# Roles and doctypes the page never offers are refused.
			with self.assertRaises(frappe.PermissionError):
				manager.add("User", "System Manager", 0)
			with self.assertRaises(frappe.PermissionError):
				manager.update("User", "System Manager", 0, "write", "1")
			with self.assertRaises(frappe.PermissionError):
				manager.remove("User", "System Manager", 0)
			with self.assertRaises(frappe.PermissionError):
				manager.get_permissions(role="System Manager")
			with self.assertRaises(frappe.PermissionError):
				manager.add("DocType", "Fundraising Admin", 0)
			with self.assertRaises(frappe.PermissionError):
				manager.reset("DocType")

			# An allowed role cannot be given rights on framework doctypes either:
			# that would be a way around every other limit.
			for doctype, level in (("User", 1), ("Custom DocPerm", 0), ("Role", 0), ("Server Script", 0)):
				with self.assertRaises(frappe.PermissionError, msg=doctype):
					manager.add(doctype, "Fundraising Admin", level)
			with self.assertRaises(frappe.PermissionError):
				manager.update("User", "Fundraising Admin", 1, "write", "1")
			with self.assertRaises(frappe.PermissionError):
				manager.get_permissions(doctype="User")

			offered = manager.get_roles_and_doctypes()
			doctypes = [d["value"] for d in offered["doctypes"]]
			for doctype in ("Organisation Lead", "Donor", "Grant Agreement", "Budget Plan"):
				self.assertIn(doctype, doctypes)
			for doctype in ("User", "Role", "Custom DocPerm", "Server Script", "DocType", "ToDo"):
				self.assertNotIn(doctype, doctypes)
			listed = {p.parent for p in manager.get_permissions(role="Fundraising Admin")}
			self.assertIn("Donor", listed)
			self.assertNotIn("User", listed)

			roles = [r["value"] for r in manager.get_roles_and_doctypes()["roles"]]
			self.assertIn("Fundraising Admin", roles)
			self.assertIn("Donor Acquisition Full Access", roles)
			self.assertNotIn("System Manager", roles)

			# What the page does offer still works.
			manager.add("Organisation Lead", "Donor Acquisition View Access", 1)
			self.assertTrue(manager.get_permissions(doctype="Organisation Lead"))
		finally:
			frappe.set_user("Administrator")
		self.assertEqual(frappe.db.count("Custom DocPerm", {"role": "System Manager"}), before)
		self.assertTrue(
			frappe.db.exists(
				"Custom DocPerm",
				{"parent": "Organisation Lead", "role": "Donor Acquisition View Access", "permlevel": 1},
			)
		)

	def test_27_user_can_be_saved_before_the_admin_field_exists(self):
		"""The "Is Fundraising Admin" field is added on migrate; a User save must not need it."""
		from funder_management_system.utils import validate_fundraising_admin

		user = frappe.new_doc("User")
		user.email = f"fms-{uid().lower()}@example.com"
		user.__dict__.pop("is_fundraising_admin", None)
		self.assertFalse(hasattr(user, "is_fundraising_admin"))

		validate_fundraising_admin(user, "before_save")
		self.assertEqual([r.role for r in user.roles], [])

		# Where the field exists and is ticked, the role is still put back.
		user.is_fundraising_admin = 1
		validate_fundraising_admin(user, "before_save")
		self.assertEqual([r.role for r in user.roles], ["Fundraising Admin"])

	def test_24_an_organisation_can_be_confirmed_again(self):
		from funder_management_system.donor_acquisition_management.doctype.organisation_lead.organisation_lead import (
			create_donor_from_lead,
		)

		org = make_org()
		first = make_lead(org, stage="Hot Lead")
		second = make_lead(org, stage="Hot Lead")

		result = create_donor_from_lead(first.name)
		self.assertEqual(result["status"], "success")
		donor = frappe.get_doc("Donor", {"lead_name": first.name})
		self.assertEqual(donor.name, org.organisation_name)

		# The same lead confirmed twice is reported, not treated as a failure.
		self.assertEqual(create_donor_from_lead(first.name)["status"], "duplicate")

		# A later lead for the same organisation renews the existing donor.
		result = create_donor_from_lead(second.name)
		self.assertEqual(result["status"], "existing", result.get("message"))
		self.assertEqual(result["donor"], donor.name)
		self.assertEqual(frappe.db.count("Donor", {"donor_name": org.organisation_name}), 1)
		donor.reload()
		self.assertEqual(donor.donor_status, "Renewed Donor")
		self.assertEqual(donor.table_donor_history[-1].donor_status, "Renewed Donor")
