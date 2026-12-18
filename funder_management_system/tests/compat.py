"""Test base classes that work on both Frappe v15 and v16.

Frappe v16 provides ``IntegrationTestCase`` and ``UnitTestCase`` in ``frappe.tests``.
Frappe v15 only has ``FrappeTestCase``, which connects to the site and rolls back what a
test class wrote, so it stands in for both there.
"""

try:
	from frappe.tests import IntegrationTestCase, UnitTestCase
except ImportError:  # Frappe v15
	from frappe.tests.utils import FrappeTestCase as IntegrationTestCase

	UnitTestCase = IntegrationTestCase

__all__ = ["IntegrationTestCase", "UnitTestCase"]
