# Copyright (c) 2025, Tech4Good Community and Contributors
# See license.txt

import frappe

from funder_management_system.funder_management_system.doctype.organisation_details.organisation_details import (
	with_scheme,
)
from funder_management_system.tests.compat import IntegrationTestCase, UnitTestCase
from funder_management_system.tests.test_logic_fixes import make_lead, uid

# On IntegrationTestCase, the doctype test records and all
# link-field test record dependencies are recursively loaded
# Use these module variables to add/remove to/from that list
EXTRA_TEST_RECORD_DEPENDENCIES = []  # eg. ["User"]
IGNORE_TEST_RECORD_DEPENDENCIES = []  # eg. ["User"]


def make_org_with_website(address):
	return frappe.get_doc(
		{"doctype": "Organisation Details", "organisation_name": f"Web {uid()}", "website_url": address}
	).insert(ignore_permissions=True)


class UnitTestOrganisationDetails(UnitTestCase):
	def test_01_a_website_typed_without_its_scheme_gets_https(self):
		for typed, complete in (
			("www.example.org", "https://www.example.org"),
			("example.org", "https://example.org"),
			("  Example.org/about?x=1#team  ", "https://Example.org/about?x=1#team"),
			("example.org:8080/path", "https://example.org:8080/path"),
			("//example.org", "https://example.org"),
		):
			self.assertEqual(with_scheme(typed), complete, typed)

	def test_02_an_address_with_a_scheme_is_left_as_it_is(self):
		for typed in (
			"https://example.org",
			"http://example.org/a",
			"HTTPS://EXAMPLE.ORG",
			"ftp://files.example.org",
		):
			self.assertEqual(with_scheme(typed), typed)

	def test_03_what_is_not_a_website_address_is_not_turned_into_one(self):
		"""These stay as typed, so Frappe refuses them as before. With https:// in front it
		would accept them."""
		for typed in (
			"example",
			"not a website",
			"name@example.org",
			"javascript:alert(1)",
			"www.example.org and more",
			"N.A",
			"1.5",
			"v2.0",
			"192.168.1.1",
		):
			self.assertEqual(with_scheme(typed), typed)

		self.assertIsNone(with_scheme(None))
		self.assertEqual(with_scheme(""), "")


class IntegrationTestOrganisationDetails(IntegrationTestCase):
	def test_11_an_organisation_is_saved_with_the_completed_address(self):
		org = make_org_with_website("www.example.org")
		self.assertEqual(
			frappe.db.get_value("Organisation Details", org.name, "website_url"), "https://www.example.org"
		)

		org.website_url = "example.org/about"
		org.save(ignore_permissions=True)
		self.assertEqual(
			frappe.db.get_value("Organisation Details", org.name, "website_url"), "https://example.org/about"
		)

		# The lead shows the address of its organisation.
		self.assertEqual(make_lead(org).website_url, "https://example.org/about")

	def test_12_an_address_that_is_not_a_website_is_still_refused(self):
		for typed in ("not a website", "javascript:alert(1)", "N.A", "1.5"):
			with self.assertRaises(frappe.ValidationError):
				make_org_with_website(typed)

	def test_13_an_organisation_needs_no_website(self):
		self.assertFalse(make_org_with_website(None).website_url)
