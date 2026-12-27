import frappe
from frappe.exceptions import LinkValidationError, MandatoryError, NonNegativeError

from funder_management_system.tests.compat import IntegrationTestCase, UnitTestCase
from funder_management_system.utils import ensure_financial_year, get_site_currency

# On IntegrationTestCase, the doctype test records and all
# link-field test record dependencies are recursively loaded
# Use these module variables to add/remove to/from that list
EXTRA_TEST_RECORD_DEPENDENCIES = []  # eg. ["User"]
IGNORE_TEST_RECORD_DEPENDENCIES = []  # eg. ["User"]


def valid_budget_plan():
	"""A Budget Plan that would save as it is, so a test can break exactly one thing.

	Budget Plans are named by the user, so the name is given.
	"""
	return frappe.get_doc(
		{
			"doctype": "Budget Plan",
			"name": f"Test Budget Plan {frappe.generate_hash(length=6)}",
			"financial_year": ensure_financial_year("2025-26"),
			# Budget Plans are kept in the site's currency.
			"currency": get_site_currency() or "USD",
		}
	)


def budget_line(**amounts):
	"""A budget breakdown row under a new category and sub-category."""
	suffix = frappe.generate_hash(length=6)
	category = frappe.get_doc({"doctype": "Budget Category", "budget_category": f"Test Category {suffix}"})
	category.insert()
	sub_category = frappe.get_doc(
		{
			"doctype": "Budget Sub-Category",
			"budget_category": category.name,
			"budget_sub_category": f"Test Sub-Category {suffix}",
		}
	)
	sub_category.insert()
	return {"budget_category": category.name, "budget_sub_category": sub_category.name, **amounts}


class UnitTestBudgetPlan(UnitTestCase):
	"""
	Unit tests for BudgetPlan.
	Use this class for testing individual functions and methods.
	"""

	def setUp(self):
		self.budget_plan = valid_budget_plan()

	def tearDown(self):
		frappe.db.rollback()

	def test_valid_plan_is_accepted(self):
		"""The plan the other tests start from saves, so their errors come from what they change"""
		self.budget_plan.insert()
		self.assertTrue(frappe.db.exists("Budget Plan", self.budget_plan.name))

	def test_required_fields(self):
		"""Test that required fields must be present"""
		self.budget_plan.financial_year = None
		with self.assertRaises(MandatoryError):
			self.budget_plan.insert()

	def test_currency_field(self):
		"""Test that the currency field must be valid"""
		self.budget_plan.currency = "INVALID_CURRENCY"
		with self.assertRaises(LinkValidationError):
			self.budget_plan.insert()

	def test_yearly_budget_non_negative(self):
		"""Test that budget amounts, which the yearly budget is the sum of, must be non-negative"""
		self.budget_plan.append("budget_breakdown", budget_line(quarter_1_budget=-5000))
		with self.assertRaises(NonNegativeError):
			self.budget_plan.insert()

	def test_yearly_budget_is_calculated(self):
		"""Test that the yearly budget is the sum of the breakdown, whatever was entered"""
		self.budget_plan.yearly_budget = 999999
		self.budget_plan.append(
			"budget_breakdown",
			budget_line(
				quarter_1_budget=100, quarter_2_budget=200, quarter_3_budget=300, quarter_4_budget=400
			),
		)
		self.budget_plan.insert()
		self.assertEqual(self.budget_plan.budget_breakdown[0].sub_total, 1000)
		self.assertEqual(self.budget_plan.total_quarter_1_budget, 100)
		self.assertEqual(self.budget_plan.yearly_budget, 1000)

	def test_amended_from_must_be_an_existing_plan(self):
		"""Test that 'amended_from' cannot point at a Budget Plan that does not exist"""
		self.budget_plan.amended_from = "Some Value"
		with self.assertRaises(LinkValidationError):
			self.budget_plan.insert()


class IntegrationTestBudgetPlan(IntegrationTestCase):
	"""
	Integration tests for BudgetPlan.
	Use this class for testing interactions between multiple components.
	"""

	def test_create_budget_plan(self):
		"""Test creating a Budget Plan"""
		budget_plan = valid_budget_plan()
		budget_plan.insert()
		self.assertTrue(frappe.db.exists("Budget Plan", budget_plan.name))

	def test_budget_plan_submission(self):
		"""Test submitting a Budget Plan"""
		budget_plan = valid_budget_plan()
		budget_plan.insert()
		budget_plan.submit()
		self.assertEqual(budget_plan.docstatus, 1)

	def test_budget_plan_deletion(self):
		"""Test deleting a Budget Plan"""
		budget_plan = valid_budget_plan()
		budget_plan.insert()
		budget_plan.delete()
		self.assertIsNone(frappe.get_value("Budget Plan", budget_plan.name, "name"))
