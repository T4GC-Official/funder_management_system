# Copyright (c) 2025, Tech4Good Community and Contributors
# See license.txt

from unittest.mock import patch

import frappe

from funder_management_system.donor_acquisition_management.doctype.organisation_lead.organisation_lead import (
	create_donor_from_lead,
	donor_of_organisation,
	donor_outcome,
)
from funder_management_system.tests.compat import IntegrationTestCase
from funder_management_system.tests.test_logic_fixes import (
	current_fy,
	make_fy,
	make_lead,
	make_org,
	random_fy_start_year,
	uid,
)
from funder_management_system.tests.test_utilisation_entry import user_with_role

# On IntegrationTestCase, the doctype test records and all
# link-field test record dependencies are recursively loaded
# Use these module variables to add/remove to/from that list
EXTRA_TEST_RECORD_DEPENDENCIES = []  # eg. ["User"]
IGNORE_TEST_RECORD_DEPENDENCIES = []  # eg. ["User"]


def make_contact(org):
	return frappe.get_doc(
		{
			"doctype": "Organisation POC",
			"organisation": org.name,
			"name1": f"Contact {uid()}",
			"email": f"contact-{uid().lower()}@example.com",
		}
	).insert(ignore_permissions=True)


def history(lead):
	return [row.lead_stage for row in frappe.get_doc("Organisation Lead", lead.name).table_lead_history]


def donors_of(org):
	"""Every donor made from a lead of this organisation."""
	leads = frappe.get_all("Organisation Lead", {"organisation_id": org.name}, pluck="name")
	return frappe.get_all("Donor", {"lead_name": ["in", leads]}, pluck="name")


class TestLeadRulesOnTheServer(IntegrationTestCase):
	"""What used to hold only in the form now holds for a lead saved any way at all.

	Every lead here is saved straight through the document, as the API and Data Import do.
	"""

	def test_01_a_new_lead_without_a_year_is_for_the_current_one(self):
		year = current_fy()
		lead = frappe.get_doc({"doctype": "Organisation Lead", "organisation_id": make_org().name}).insert()
		self.assertEqual(lead.financial_year_of_reachout, year)

	def test_02_an_older_lead_without_a_year_is_asked_for_it(self):
		lead = make_lead(make_org())
		frappe.db.set_value("Organisation Lead", lead.name, "financial_year_of_reachout", None)
		lead.reload()
		lead.disposition_note = "Called again"
		self.assertRaises(frappe.MandatoryError, lead.save)

	def test_03_the_name_is_the_organisations(self):
		org = make_org()
		lead = frappe.get_doc(
			{"doctype": "Organisation Lead", "organisation_id": org.name, "lead_name": "Somebody Else"}
		).insert()
		self.assertEqual(lead.lead_name, org.organisation_name)

	def test_04_the_history_is_written_on_every_change_it_records(self):
		lead = make_lead(make_org(), disposition_note="Found in the sector mapping")
		self.assertEqual(history(lead), ["New Lead"])
		self.assertEqual(lead.table_lead_history[0].financial_year, lead.financial_year_of_reachout)
		self.assertEqual(lead.table_lead_history[0].note, "Found in the sector mapping")

		lead.lead_stage = "Warm Lead"
		lead.save()
		self.assertEqual(history(lead), ["New Lead", "Warm Lead"])

		# A new note is a new line, with the stage it was written in.
		lead.disposition_note = "Asked for the annual report"
		lead.save()
		self.assertEqual(history(lead), ["New Lead", "Warm Lead", "Warm Lead"])
		self.assertEqual(lead.table_lead_history[-1].note, "Asked for the annual report")

		# A save that changes none of it adds nothing.
		lead.purpose_of_funding = "Skilling"
		lead.save()
		self.assertEqual(len(history(lead)), 3)

	def test_05_the_history_cannot_be_written_from_outside(self):
		lead = make_lead(make_org())
		lead.append("table_lead_history", {"lead_stage": "Confirmed Lead", "note": "Not true"})
		lead.table_lead_history[0].lead_stage = "Hot Lead"
		lead.save()
		self.assertEqual(history(lead), ["New Lead"])

		# Nor with a new lead.
		other = make_lead(
			make_org(), table_lead_history=[{"lead_stage": "Hot Lead"}, {"lead_stage": "Cold Lead"}]
		)
		self.assertEqual(history(other), ["New Lead"])

	def test_06_a_lead_that_moved_on_cannot_go_back_to_new(self):
		lead = make_lead(make_org(), stage="Hot Lead")
		lead.lead_stage = "New Lead"
		self.assertRaises(frappe.ValidationError, lead.save)

		# Any other move is allowed, and a New lead can stay New.
		lead.reload()
		lead.lead_stage = "Cold Lead"
		lead.save()
		fresh = make_lead(make_org())
		fresh.disposition_note = "Still new"
		fresh.save()
		self.assertEqual(fresh.lead_stage, "New Lead")

	def test_07_a_contact_must_belong_to_the_leads_organisation(self):
		org, other_org = make_org(), make_org()
		own, foreign = make_contact(org), make_contact(other_org)

		lead = make_lead(org, assigned_poc=[{"organisation_poc_name": own.name}])
		lead.append("assigned_poc", {"organisation_poc_name": foreign.name})
		self.assertRaises(frappe.ValidationError, lead.save)
		self.assertRaises(
			frappe.ValidationError, make_lead, org, assigned_poc=[{"organisation_poc_name": foreign.name}]
		)

		# A contact of another organisation that is already on a lead does not block it.
		lead.reload()
		row = lead.assigned_poc[0]
		frappe.db.set_value("POC Assigned", row.name, "organisation_poc_name", foreign.name)
		lead.reload()
		lead.lead_stage = "Warm Lead"
		lead.save()
		self.assertEqual(lead.lead_stage, "Warm Lead")

	def test_08_a_new_lead_gets_the_whole_compliance_checklist(self):
		for _i in range(25):
			frappe.get_doc({"doctype": "Compliance Checklist", "compliance_name": f"Item {uid()}"}).insert(
				ignore_permissions=True
			)
		items = frappe.db.count("Compliance Checklist")
		self.assertGreater(items, 20)

		lead = make_lead(make_org())
		self.assertEqual(len(lead.compliance_checklist), items)

		# A checklist that comes with the lead is kept as it is.
		own = frappe.get_all("Compliance Checklist", pluck="name", limit=1)
		lead = make_lead(make_org(), compliance_checklist=[{"compliance_name": own[0]}])
		self.assertEqual([row.compliance_name for row in lead.compliance_checklist], own)


class TestConfirmingALead(IntegrationTestCase):
	"""Saving a lead as Confirmed is what makes or renews the donor of its organisation."""

	def test_11_a_lead_saved_as_confirmed_makes_the_donor(self):
		org = make_org()
		contact = make_contact(org)
		lead = make_lead(org, stage="Hot Lead", assigned_poc=[{"organisation_poc_name": contact.name}])
		self.assertEqual(donors_of(org), [])

		lead.lead_stage = "Confirmed Lead"
		lead.save()

		donor = frappe.get_doc("Donor", {"lead_name": lead.name})
		self.assertEqual(donor.name, org.organisation_name)
		self.assertEqual(donor.donor_status, "New Donor")
		self.assertEqual([row.donor_status for row in donor.table_donor_history], ["New Donor"])
		self.assertEqual([row.organisation_poc_name for row in donor.assigned_poc], [contact.name])
		self.assertEqual(
			len(donor.engagement_checklist_table), frappe.db.count("Engagement Checklist Master")
		)

		# Saving the confirmed lead again changes nothing about the donor.
		lead.disposition_note = "MoU filed"
		lead.save()
		donor.reload()
		self.assertEqual(donor.donor_status, "New Donor")
		self.assertEqual(len(donor.table_donor_history), 1)

	def test_12_a_lead_that_arrives_confirmed_makes_the_donor_too(self):
		"""The API and Data Import insert a lead in whatever stage they are given."""
		org = make_org()
		lead = make_lead(org, stage="Confirmed Lead")
		self.assertEqual(history(lead), ["Confirmed Lead"])
		self.assertEqual(donors_of(org), [org.organisation_name])

	def test_13_a_later_lead_renews_the_donor_also_after_a_rename(self):
		org = make_org()
		first = make_lead(org, stage="Confirmed Lead")
		donor = frappe.get_doc("Donor", {"lead_name": first.name})

		org.organisation_name = f"Renamed {uid()}"
		org.save(ignore_permissions=True)

		next_year = make_fy(random_fy_start_year())
		second = make_lead(org, stage="Hot Lead", financial_year=next_year)
		self.assertEqual(donor_outcome(org.name, second.name)["action"], "renew")
		second.lead_stage = "Confirmed Lead"
		second.save()

		self.assertEqual(donors_of(org), [donor.name])
		donor.reload()
		self.assertEqual(donor.donor_status, "Renewed Donor")
		self.assertEqual(
			[row.donor_status for row in donor.table_donor_history], ["New Donor", "Renewed Donor"]
		)

		# A third confirmed lead finds the donor renewed and leaves it so.
		third = make_lead(org, stage="Confirmed Lead", financial_year=make_fy(random_fy_start_year()))
		donor.reload()
		self.assertEqual(len(donor.table_donor_history), 2)
		self.assertEqual(donor_outcome(org.name, third.name)["action"], "none")

	def test_14_a_confirmed_lead_can_leave_and_come_back_without_touching_the_donor(self):
		org = make_org()
		lead = make_lead(org, stage="Confirmed Lead")

		lead.lead_stage = "Dropped Lead"
		lead.save()
		lead.lead_stage = "Confirmed Lead"
		lead.save()

		donor = frappe.get_doc("Donor", {"lead_name": lead.name})
		self.assertEqual(donors_of(org), [donor.name])
		self.assertEqual(donor.donor_status, "New Donor")
		self.assertEqual(len(donor.table_donor_history), 1)
		self.assertEqual(history(lead), ["Confirmed Lead", "Dropped Lead", "Confirmed Lead"])

	def test_15_a_lead_is_not_confirmed_when_its_donor_cannot_be_made(self):
		lead = make_lead(make_org(), stage="Hot Lead")
		lead.lead_stage = "Confirmed Lead"
		with patch(
			"funder_management_system.engagement_module.doctype.donor.donor.Donor.validate",
			side_effect=frappe.ValidationError("no donor today"),
		):
			# The error leaves the save, so the request that made it is rolled back whole.
			self.assertRaises(frappe.ValidationError, lead.save)

	def test_16_what_the_form_is_told_before_it_asks(self):
		org = make_org()
		self.assertEqual(
			donor_outcome(org.name),
			{"action": "create", "donor": org.organisation_name, "stored_stage": None},
		)
		# The form measures a change of stage against what is stored, not what it last showed.
		hot = make_lead(make_org(), stage="Hot Lead")
		hot.lead_stage = "Confirmed Lead"
		self.assertEqual(donor_outcome(hot.organisation_id, hot.name)["stored_stage"], "Hot Lead")

		year = current_fy()
		lead = make_lead(org, stage="Confirmed Lead")
		told = donor_outcome(org.name, lead.name)
		self.assertEqual(told["action"], "none")
		self.assertEqual(told["stored_stage"], "Confirmed Lead")
		self.assertTrue(told["from_this_lead"])
		self.assertEqual((told["donor"], told["donor_status"]), (org.organisation_name, "New Donor"))
		self.assertEqual((told["first_lead"], told["first_year"]), (lead.name, year))

		# Asked for another lead of the organisation, or for none, it is a renewal.
		self.assertEqual(donor_outcome(org.name)["action"], "renew")

	def test_17_confirming_needs_the_right_to_edit_the_lead(self):
		org = make_org()
		lead = make_lead(org, stage="Hot Lead")
		viewer = user_with_role("Donor Acquisition View Access")
		outsider = user_with_role("Utilisation Module View Access")
		editor = user_with_role("Donor Acquisition Full Access")
		self.addCleanup(frappe.set_user, "Administrator")

		for user in (outsider, viewer):
			frappe.set_user(user)
			self.assertRaises(frappe.PermissionError, create_donor_from_lead, lead.name)
		frappe.set_user(outsider)
		self.assertRaises(frappe.PermissionError, donor_outcome, org.name)

		frappe.set_user("Administrator")
		self.assertEqual(donors_of(org), [])
		self.assertEqual(frappe.db.get_value("Organisation Lead", lead.name, "lead_stage"), "Hot Lead")

		# Whoever may edit leads may confirm one, without any right on Donor itself.
		frappe.set_user(editor)
		self.assertFalse(frappe.has_permission("Donor", "create"))
		editable = frappe.get_doc("Organisation Lead", lead.name)
		editable.lead_stage = "Confirmed Lead"
		editable.save()

		frappe.set_user("Administrator")
		self.assertEqual(donors_of(org), [org.organisation_name])

	def test_18_a_lead_confirmed_before_donors_were_made_here_can_get_one(self):
		org = make_org()
		lead = make_lead(org, stage="Hot Lead")
		frappe.db.set_value("Organisation Lead", lead.name, "lead_stage", "Confirmed Lead")
		self.assertIsNone(donor_of_organisation(org.name, org.organisation_name))

		self.assertEqual(create_donor_from_lead(lead.name)["status"], "success")
		self.assertEqual(donors_of(org), [org.organisation_name])


class TestADonorStartsComplete(IntegrationTestCase):
	def test_21_a_donor_saved_without_the_form_has_its_history_and_checklist(self):
		org = make_org()
		lead = make_lead(org)
		donor = frappe.get_doc(
			{"doctype": "Donor", "lead_name": lead.name, "donor_name": org.organisation_name}
		).insert(ignore_permissions=True)

		self.assertEqual(donor.donor_status, "New Donor")
		self.assertEqual([row.donor_status for row in donor.table_donor_history], ["New Donor"])
		self.assertEqual(
			len(donor.engagement_checklist_table), frappe.db.count("Engagement Checklist Master")
		)

		donor.donor_status = "Dropped"
		donor.save(ignore_permissions=True)
		donor.save(ignore_permissions=True)
		self.assertEqual([row.donor_status for row in donor.table_donor_history], ["New Donor", "Dropped"])


class TestTheFormTakesAddedFields(IntegrationTestCase):
	def test_31_a_field_added_at_the_end_gets_a_section_of_its_own(self):
		"""Customize Form puts a new field after the last one. The last one must not be in the
		column of the donor and the history, where an added field has no card to sit in."""
		fields = frappe.get_doc("DocType", "Organisation Lead").fields
		history = next(field.idx for field in fields if field.fieldname == "table_lead_history")

		self.assertEqual(fields[-1].fieldtype, "Section Break")
		self.assertGreater(fields[-1].idx, history)
