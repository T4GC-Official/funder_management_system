# Copyright (c) 2025, Tech4Good Community and Contributors
# See license.txt

# import frappe
from funder_management_system.tests.compat import IntegrationTestCase, UnitTestCase

# On IntegrationTestCase, the doctype test records and all
# link-field test record dependencies are recursively loaded
# Use these module variables to add/remove to/from that list
EXTRA_TEST_RECORD_DEPENDENCIES = []  # eg. ["User"]
IGNORE_TEST_RECORD_DEPENDENCIES = []  # eg. ["User"]


class UnitTestEngagementChecklistMaster(UnitTestCase):
	"""
	Unit tests for EngagementChecklistMaster.
	Use this class for testing individual functions and methods.
	"""

	pass


class IntegrationTestEngagementChecklistMaster(IntegrationTestCase):
	"""
	Integration tests for EngagementChecklistMaster.
	Use this class for testing interactions between multiple components.
	"""

	pass
