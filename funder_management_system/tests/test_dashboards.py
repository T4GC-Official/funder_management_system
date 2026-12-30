# Copyright (c) 2026, Tech4Good Community and contributors
# For license information, please see license.txt

"""Regression tests for the three dashboards: who may read their figures, and the figures.

Like ``test_logic_fixes``, every test builds its own records in a far-future financial
year, so the tests do not depend on each other or on data already present on the site.
"""

import inspect

import frappe
from frappe.utils import flt

import funder_management_system.number_card_util as number_cards
from funder_management_system.budget_planning.page.cashflow_dashboard import cashflow_dashboard
from funder_management_system.donor_acquisition_management.page.donor_acquisition_ma import (
	donor_acquisition_ma,
)
from funder_management_system.funder_management_system.dashboard_chart_source.top_donors import (
	top_donors,
)
from funder_management_system.funder_management_system.page.fundraising_dashboard import (
	fundraising_dashboard,
)
from funder_management_system.tests.compat import IntegrationTestCase
from funder_management_system.tests.test_logic_fixes import (
	MoneyFixture,
	expense_items,
	make_budget_plan,
	make_category,
	make_donor,
	make_fy,
	make_grant,
	make_lead,
	make_org,
	make_utilisation,
	random_fy_start_year,
	uid,
)

EXTRA_TEST_RECORD_DEPENDENCIES = []
IGNORE_TEST_RECORD_DEPENDENCIES = []

FUNDRAISING_ROLE = "Fundraising Dashboard Access"
CASHFLOW_ROLE = "Cashflow Dashboard Access"
DONOR_ACQUISITION_ROLE = "Donor Acquisition Dashboard Access"
TOP_DONORS_CHART = "Top 5 Donors - Current FY"


def whitelisted_functions(module):
	"""Every function the module itself defines and opens to the browser."""
	return {
		name: function
		for name, function in inspect.getmembers(module, inspect.isfunction)
		if function.__module__ == module.__name__ and function in frappe.whitelisted
	}


def chart_values(chart):
	"""{label: [value of each dataset]} for a chart response."""
	return {
		label: [flt(dataset["values"][index]) for dataset in chart["datasets"]]
		for index, label in enumerate(chart["labels"])
	}


class TestDashboardAccess(IntegrationTestCase):
	"""The figures behind a dashboard are for the people who may open that dashboard."""

	def setUp(self):
		super().setUp()
		# Room to create users whatever the site already holds.
		original = frappe.local.conf.get("max_users")
		frappe.local.conf["max_users"] = frappe.db.count("User") + 100
		self.addCleanup(self.set_user_cap, original)
		self.addCleanup(frappe.set_user, "Administrator")

	@staticmethod
	def set_user_cap(value):
		if value is None:
			frappe.local.conf.pop("max_users", None)
		else:
			frappe.local.conf["max_users"] = value

	def make_user(self, *roles):
		# Nothing here commits, so the users go away with the rollback after the class.
		email = f"fms-{uid().lower()}@example.com"
		user = frappe.get_doc(
			{"doctype": "User", "email": email, "first_name": "FMS Test", "send_welcome_email": 0}
		).insert(ignore_permissions=True)
		if roles:
			user.add_roles(*roles)
		return user.name

	def assert_allowed(self, user, function, *args, **kwargs):
		frappe.set_user(user)
		try:
			function(*args, **kwargs)
		finally:
			frappe.set_user("Administrator")

	def assert_refused(self, user, function, *args, **kwargs):
		frappe.set_user(user)
		try:
			with self.assertRaises(frappe.PermissionError, msg=f"{function.__name__} as {user}"):
				function(*args, **kwargs)
		finally:
			frappe.set_user("Administrator")

	def test_34_page_figures_need_the_role_of_that_page(self):
		year = [make_fy(random_fy_start_year())]
		website_user = self.make_user()
		pages = [
			(fundraising_dashboard, FUNDRAISING_ROLE, CASHFLOW_ROLE),
			(cashflow_dashboard, CASHFLOW_ROLE, DONOR_ACQUISITION_ROLE),
			(donor_acquisition_ma, DONOR_ACQUISITION_ROLE, FUNDRAISING_ROLE),
		]

		for module, own_role, other_role in pages:
			functions = whitelisted_functions(module)
			self.assertTrue(functions, module.__name__)
			member = self.make_user(own_role)
			outsider = self.make_user(other_role)

			for name, function in functions.items():
				with self.subTest(method=f"{module.__name__}.{name}"):
					self.assert_allowed(member, function, year)
					self.assert_refused(outsider, function, year)
					self.assert_refused(website_user, function, year)

	def test_35_number_card_figures_need_the_matching_dashboard(self):
		cards = {
			FUNDRAISING_ROLE: [
				number_cards.get_total_funds_received_current_fy,
				number_cards.get_total_expenditure_current_fy,
				number_cards.get_total_active_donors_current_fy,
				number_cards.get_total_active_grant_agreements_current_fy,
			],
			DONOR_ACQUISITION_ROLE: [
				number_cards.get_total_leads_by_finanacial_year,
				number_cards.get_conversion_rate_by_fy,
				number_cards.get_churn_rate_fy,
			],
		}
		self.assertEqual(
			{function.__name__ for functions in cards.values() for function in functions},
			set(whitelisted_functions(number_cards)),
			"every number card method is covered by this test",
		)

		website_user = self.make_user()
		cashflow_user = self.make_user(CASHFLOW_ROLE)
		system_manager = self.make_user("System Manager")

		for role, functions in cards.items():
			member = self.make_user(role)
			for function in functions:
				with self.subTest(method=function.__name__):
					self.assert_allowed(member, function)
					# Frappe shows these cards to System Managers, so they keep working there.
					self.assert_allowed(system_manager, function)
					self.assert_refused(cashflow_user, function)
					self.assert_refused(website_user, function)

	def test_36_top_donors_chart_is_refused_even_when_its_figures_are_cached(self):
		cache_key = f"chart-data:{TOP_DONORS_CHART}"
		self.addCleanup(frappe.cache.delete_value, cache_key)

		website_user = self.make_user()
		cashflow_user = self.make_user(CASHFLOW_ROLE)
		member = self.make_user(FUNDRAISING_ROLE)

		# A chart's figures can sit in the cache, and a cache hit never reaches the function
		# body. The check therefore has to come before the cache is read.
		cached = {"labels": ["Cached donor"], "datasets": [{"name": "Top 5 Donors", "values": [1]}]}
		frappe.cache.set_value(cache_key, frappe.as_json(cached))

		frappe.set_user(member)
		self.assertEqual(top_donors.get(chart_name=TOP_DONORS_CHART)["labels"], ["Cached donor"])
		frappe.set_user("Administrator")
		self.assert_refused(cashflow_user, top_donors.get, chart_name=TOP_DONORS_CHART)
		self.assert_refused(website_user, top_donors.get, chart_name=TOP_DONORS_CHART)


class TestDashboardFigures(IntegrationTestCase):
	def test_37_received_vs_utilised_counts_only_the_selected_years(self):
		start_year = random_fy_start_year()
		first_year, second_year = make_fy(start_year), make_fy(start_year + 1)
		donor = make_donor()
		grant = make_grant(
			donor,
			start_year,
			total=1000,
			grant_agreement_end_date=f"{start_year + 2}-03-31",
			tranches=[
				{
					"tranche_amount": 300,
					"due_date": f"{start_year}-06-15",
					"received_on": f"{start_year}-06-10",
				},
				{
					"tranche_amount": 500,
					"due_date": f"{start_year + 1}-06-15",
					"received_on": f"{start_year + 1}-06-10",
				},
			],
		)
		category, (sub_category,) = make_category()
		for year, tranche, amount in ((first_year, "Tranche-1", 100), (second_year, "Tranche-2", 60)):
			plan = make_budget_plan(year, [(category.name, sub_category.name, 250, 250, 250, 250)])
			make_utilisation(
				grant, plan, category.name, sub_category.name, [("Spend", amount)], tranche=tranche
			)

		expected = {
			(first_year,): [300, 100],
			(second_year,): [500, 60],
			(first_year, second_year): [800, 160],
		}
		for years, (received, utilised) in expected.items():
			with self.subTest(years=years):
				chart = fundraising_dashboard.get_funds_received_vs_utilised(list(years))
				self.assertEqual(chart_values(chart), {donor.name: [received, utilised]})

				# The chart and the cards beside it are the same money, so they add up the same.
				funds_card = fundraising_dashboard.get_total_funds_raised(list(years))["value"]
				spend_card = fundraising_dashboard.get_total_expenditure(list(years))["value"]
				self.assertIn(f"{received:.2f}", funds_card)
				self.assertIn(f"{utilised:.2f}", spend_card)

	def test_38_spending_without_a_donor_still_reaches_the_chart(self):
		fx = MoneyFixture()
		urn = fx.utilise([("With donor", 70), ("Loose", 30)])
		loose = expense_items(urn)[-1]
		# Older expenses may have neither field filled.
		frappe.db.set_value("Expense Item", loose, {"donor": None, "grant_agreement": None})

		chart = chart_values(fundraising_dashboard.get_funds_received_vs_utilised([fx.fy]))

		self.assertEqual(chart[fx.donor.name][1], 70)
		self.assertEqual(sum(utilised for _received, utilised in chart.values()), 100)
		self.assertIn("100.00", fundraising_dashboard.get_total_expenditure([fx.fy])["value"])

	def test_39_a_budgeted_category_without_spending_is_shown(self):
		fx = MoneyFixture()  # allocates 1000 to fx.category
		unspent, (unspent_sub,) = make_category()
		make_budget_plan(fx.fy, [(unspent.name, unspent_sub.name, 100, 100, 100, 100)])
		fx.utilise([("A", 50)])

		chart = chart_values(cashflow_dashboard.get_budget_category_wise_utilisation([fx.fy]))

		self.assertEqual(chart, {fx.category.name: [1000, 50], unspent.name: [400, 0]})

	def test_40_a_template_named_like_a_plan_does_not_add_to_its_budget(self):
		fx = MoneyFixture()  # yearly budget 1000
		frappe.get_doc(
			{
				"doctype": "Budget Plan Template",
				"name": fx.plan.name,
				"budget_detail": [
					{
						"budget_category": fx.category.name,
						"budget_sub_category": fx.sub_category.name,
						"quarter_1_budget": 40,
					}
				],
			}
		).insert(ignore_permissions=True)

		by_category = chart_values(cashflow_dashboard.get_budget_category_wise([fx.fy]))
		by_sub_category = chart_values(cashflow_dashboard.get_budget_sub_category_wise([fx.fy]))

		self.assertEqual(by_category, {fx.category.name: [1000]})
		self.assertEqual(by_sub_category, {fx.sub_category.name: [1000]})

	def test_41_leads_without_a_category_are_named_in_the_chart(self):
		year = make_fy(random_fy_start_year())
		for _ in range(2):
			make_lead(make_org(), financial_year=year)

		chart = donor_acquisition_ma.get_leads_by_category([year])

		self.assertEqual(chart_values(chart), {"Not Set": [2]})
		# The page opens the list of these leads by the stored value, which is none.
		self.assertEqual(chart["keys"], [None])

	def test_46_stages_are_listed_in_pipeline_order_with_the_empty_ones(self):
		year = make_fy(random_fy_start_year())
		for stage in ("Dropped Lead", "Hot Lead", "Hot Lead", "New Lead"):
			make_lead(make_org(), stage=stage, financial_year=year)

		chart = donor_acquisition_ma.get_leads_by_lead_stages([year])

		self.assertEqual(
			chart["labels"],
			["New Lead", "Warm Lead", "Hot Lead", "Confirmed Lead", "Cold Lead", "Dropped Lead"],
		)
		self.assertEqual(chart["keys"], chart["labels"])
		self.assertEqual(chart["datasets"][0]["values"], [1, 0, 2, 0, 0, 1])

	def test_47_cards_say_what_their_figures_are_made_of(self):
		year = make_fy(random_fy_start_year())
		for stage in ("Confirmed Lead", "Cold Lead", "Dropped Lead", "Warm Lead"):
			make_lead(make_org(), stage=stage, financial_year=year)

		cards = {card["label"]: card for card in donor_acquisition_ma.get_number_cards([year])}

		self.assertEqual(cards["Total Leads"]["value"], 4)
		self.assertEqual(cards["Total Leads"]["footer"], f"Reached out to in {year}")
		self.assertEqual(cards["Conversion Rate"]["value"], "25.00")
		self.assertEqual(cards["Conversion Rate"]["footer"], "1 of 4 leads are confirmed")
		self.assertEqual(cards["Churn Rate"]["value"], "50.00")
		self.assertEqual(cards["Churn Rate"]["footer"], "2 of 4 leads are cold or dropped")

		both = donor_acquisition_ma.get_number_cards([year, make_fy(random_fy_start_year())])
		self.assertEqual(both[0]["footer"], "Reached out to in 2 financial years")

		# A year with no leads has nothing to explain.
		empty = make_fy(random_fy_start_year())
		for card in donor_acquisition_ma.get_number_cards([empty]):
			self.assertFalse(card["footer"], card["label"])

	def test_48_other_lead_charts_put_the_largest_group_first(self):
		year = make_fy(random_fy_start_year())
		small, large = (
			frappe.get_doc({"doctype": "Category", "category": f"Category {uid()}"}).insert(
				ignore_permissions=True
			)
			for _ in range(2)
		)
		make_lead(make_org(), financial_year=year, lead_category=small.name)
		for _ in range(2):
			make_lead(make_org(), financial_year=year, lead_category=large.name)

		chart = donor_acquisition_ma.get_leads_by_category([year])

		self.assertEqual(chart["labels"], [large.name, small.name])
		self.assertEqual(chart["keys"], [large.name, small.name])
		self.assertEqual(chart["datasets"][0]["values"], [2, 1])


class TestOneCurrency(IntegrationTestCase):
	"""Every amount in FMS is in the site's currency, and so is every Budget Plan."""

	def use_site_currency(self, currency):
		original = frappe.defaults.get_global_default("currency")
		self.addCleanup(self.set_site_currency, original)
		self.set_site_currency(currency)

	@staticmethod
	def set_site_currency(currency):
		if currency:
			frappe.defaults.set_global_default("currency", currency)
		else:
			frappe.defaults.clear_default("currency", parent="__default")

	def new_plan(self, financial_year, **values):
		category, (sub_category,) = make_category()
		return frappe.get_doc(
			{
				"doctype": "Budget Plan",
				"name": f"BP {uid()}",
				"financial_year": financial_year,
				"budget_breakdown": [
					{
						"budget_category": category.name,
						"budget_sub_category": sub_category.name,
						"quarter_1_budget": 100,
					}
				],
				**values,
			}
		)

	def test_42_a_budget_plan_in_another_currency_is_refused(self):
		self.use_site_currency("INR")
		year = make_fy(random_fy_start_year())

		with self.assertRaises(frappe.ValidationError) as refusal:
			self.new_plan(year, currency="USD").insert(ignore_permissions=True)
		self.assertIn("INR", str(refusal.exception))

		same = self.new_plan(year, currency="INR").insert(ignore_permissions=True)
		self.assertEqual(same.currency, "INR")

		# Left out, the currency is the site's.
		unnamed = self.new_plan(year).insert(ignore_permissions=True)
		self.assertEqual(unnamed.currency, "INR")

	def test_43_an_existing_plan_cannot_be_moved_to_another_currency(self):
		self.use_site_currency("INR")
		plan = self.new_plan(make_fy(random_fy_start_year()), currency="INR").insert(ignore_permissions=True)

		plan.currency = "USD"
		with self.assertRaises(frappe.ValidationError):
			plan.save(ignore_permissions=True)

	def test_44_a_site_without_a_currency_does_not_block_budget_plans(self):
		self.use_site_currency(None)

		plan = self.new_plan(make_fy(random_fy_start_year()), currency="USD").insert(ignore_permissions=True)

		self.assertEqual(plan.currency, "USD")

	def test_45_total_budget_card_matches_the_budget_chart(self):
		self.use_site_currency("INR")
		fx = MoneyFixture()  # one plan of 1000
		older = make_budget_plan(fx.fy, [(fx.category.name, fx.sub_category.name, 100, 100, 100, 100)])
		# A plan saved in another currency before the rule existed.
		frappe.db.set_value("Budget Plan", older.name, "currency", "USD")

		card = cashflow_dashboard.get_total_budget([fx.fy])["value"]
		planned = chart_values(cashflow_dashboard.get_budget_level_utilisation([fx.fy]))[fx.fy][0]

		self.assertEqual(planned, 1400)
		self.assertIn("1400.00", card)
