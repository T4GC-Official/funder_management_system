# Copyright (c) 2025, Tech4Good Community and contributors
# For license information, please see license.txt

import frappe  # type: ignore
from frappe import _  # type: ignore
from frappe.model.document import Document  # type: ignore
from frappe.utils import now_datetime  # type: ignore

from funder_management_system.utils import get_current_financial_year

NEW = "New Lead"
CONFIRMED = "Confirmed Lead"
RENEWED = "Renewed Donor"

# What one line of the lead history records: (field of the lead, field of the history line).
HISTORY_FIELDS = (
	("lead_stage", "lead_stage"),
	("financial_year_of_reachout", "financial_year"),
	("lead_category", "lead_category"),
	("disposition_note", "note"),
)

# What a new donor takes over from each contact of its lead.
CONTACT_FIELDS = (
	"organisation_poc_name",
	"designation",
	"phone",
	"preferrend_means_of_communication",
	"internal_poc_name",
	"status",
	"email",
)


class OrganisationLead(Document):
	"""A lead's rules live here, so they hold however the lead is saved: from the form, the
	API, Data Import or a board."""

	def validate(self):
		self.set_organisation_name()
		self.set_financial_year()
		self.validate_stage()
		self.validate_contacts()
		self.add_compliance_checklist()
		self.write_history()

	def on_update(self):
		if self.lead_stage == CONFIRMED and self.stage_before_save() != CONFIRMED:
			self.make_or_renew_donor()

	def stage_before_save(self) -> str | None:
		before = self.get_doc_before_save()
		return before.lead_stage if before else None

	def set_organisation_name(self):
		if self.organisation_id:
			self.lead_name = frappe.db.get_value(
				"Organisation Details", self.organisation_id, "organisation_name"
			)

	def set_financial_year(self):
		"""A new lead with no year belongs to the current one.

		A lead saved earlier without a year is not given one here: which year it was for is
		its user's to say, and the field is mandatory, so the next save asks.
		"""
		if self.financial_year_of_reachout or not self.is_new():
			return

		self.financial_year_of_reachout = default_financial_year()

	def validate_stage(self):
		before = self.stage_before_save()
		if self.lead_stage == NEW and before and before != NEW:
			frappe.throw(
				_("A lead that has reached {0} cannot go back to {1}.").format(
					frappe.bold(before), frappe.bold(NEW)
				),
				title=_("Stage Not Allowed"),
			)

	def validate_contacts(self):
		"""A contact put on the lead must be one of its organisation's.

		Only contacts new to the lead are checked, so a lead that already carries another
		organisation's contact can still be saved while that row is left alone.
		"""
		before = self.get_doc_before_save()
		known = set()
		if before and before.organisation_id == self.organisation_id:
			known = {row.organisation_poc_name for row in before.assigned_poc}

		for row in self.assigned_poc:
			if not row.organisation_poc_name or row.organisation_poc_name in known:
				continue

			organisation = frappe.db.get_value("Organisation POC", row.organisation_poc_name, "organisation")
			if organisation != self.organisation_id:
				frappe.throw(
					_("Row {0}: {1} is not a contact of {2}.").format(
						row.idx, frappe.bold(row.organisation_poc_name), frappe.bold(self.lead_name)
					),
					title=_("Contact of Another Organisation"),
				)

	def add_compliance_checklist(self):
		"""A new lead that brings no checklist gets every item of the master."""
		if not self.is_new() or self.compliance_checklist:
			return

		for item in frappe.get_all("Compliance Checklist", pluck="name"):
			self.append("compliance_checklist", {"compliance_name": item})

	def write_history(self):
		"""Keep the history as it was stored and add a line when something it records changed.

		The history is written here and nowhere else: lines sent with the lead are dropped,
		so it cannot be edited by hand, and a lead that never passed through the form gets
		its lines all the same.
		"""
		before = self.get_doc_before_save()
		stored = [row.as_dict() for row in before.table_lead_history] if before else []
		self.set("table_lead_history", stored)

		changed = not before or any(
			(before.get(lead_field) or "") != (self.get(lead_field) or "")
			for lead_field, _history_field in HISTORY_FIELDS
		)
		if changed or not stored:
			line = {history_field: self.get(lead_field) for lead_field, history_field in HISTORY_FIELDS}
			self.append("table_lead_history", {"date": now_datetime(), **line})

	def make_or_renew_donor(self):
		"""Give the lead's organisation its donor, or renew the one it has.

		Runs in the save that confirms the lead, so the lead and the donor are stored
		together or not at all. The donor is written for the user: whoever may save the lead
		as Confirmed may confirm it, with or without rights on Donor itself.
		"""
		donor_name = donor_of_organisation(self.organisation_id, self.lead_name)
		if not donor_name:
			donor = frappe.new_doc("Donor")
			donor.lead_name = self.name
			donor.donor_name = self.lead_name
			for contact in self.assigned_poc:
				donor.append(
					"assigned_poc", {fieldname: contact.get(fieldname) for fieldname in CONTACT_FIELDS}
				)
			donor.insert(ignore_permissions=True)
			return

		donor = frappe.get_doc("Donor", donor_name)
		if donor.lead_name == self.name or donor.donor_status == RENEWED:
			return

		donor.donor_status = RENEWED
		donor.save(ignore_permissions=True)


def donor_of_organisation(organisation: str, organisation_name: str | None = None) -> str | None:
	"""The donor an organisation already has.

	It is the donor made from any of the organisation's leads, so it is still found after
	the organisation is renamed; failing that, the donor that carries the organisation's name.
	"""
	lead = frappe.qb.DocType("Organisation Lead")
	donor = frappe.qb.DocType("Donor")
	rows = (
		frappe.qb.from_(donor)
		.join(lead)
		.on(lead.name == donor.lead_name)
		.select(donor.name)
		.where(lead.organisation_id == organisation)
		.orderby(donor.creation)
		.limit(1)
		.run()
	)
	if rows:
		return rows[0][0]

	if organisation_name and frappe.db.exists("Donor", organisation_name):
		return organisation_name

	return None


@frappe.whitelist()
def default_financial_year() -> str | None:
	"""The year a new lead starts on: the current financial year, if the site has it."""
	current = get_current_financial_year()
	return current if frappe.db.exists("Financial Year", current) else None


@frappe.whitelist()
def donor_outcome(organisation: str, lead: str | None = None) -> dict:
	"""The donor an organisation has, and what saving one of its leads as Confirmed will do.

	For the lead form: the question it asks at Save and the donor card. A user who may read
	leads may ask, whether or not they may read donors.
	"""
	frappe.has_permission("Organisation Lead", "read", throw=True)

	# The stage the lead is stored with, so the form asks about the change that a save will
	# really make, whatever it last showed.
	stored_stage = frappe.db.get_value("Organisation Lead", lead, "lead_stage") if lead else None

	organisation_name = frappe.db.get_value("Organisation Details", organisation, "organisation_name")
	donor_name = donor_of_organisation(organisation, organisation_name)
	if not donor_name:
		return {"action": "create", "donor": organisation_name, "stored_stage": stored_stage}

	donor = frappe.db.get_value(
		"Donor", donor_name, ["name", "donor_status", "lead_name", "creation"], as_dict=True
	)
	from_this_lead = bool(lead) and donor.lead_name == lead
	return {
		"action": "none" if from_this_lead or donor.donor_status == RENEWED else "renew",
		"donor": donor.name,
		"donor_status": donor.donor_status,
		"from_this_lead": from_this_lead,
		"first_lead": donor.lead_name,
		"first_year": frappe.db.get_value("Organisation Lead", donor.lead_name, "financial_year_of_reachout"),
		"created_on": donor.creation,
		"stored_stage": stored_stage,
	}


@frappe.whitelist(methods=["POST"])
def create_donor_from_lead(lead_name: str) -> dict:
	"""Confirm a lead, which makes or renews the donor of its organisation.

	The form no longer calls this: it saves the lead as Confirmed, and the save does the
	rest. It is kept for other callers, and for a lead that was confirmed before donors
	were made on the server and so has none. The caller needs the right to edit the lead.
	"""
	lead = frappe.get_doc("Organisation Lead", lead_name)
	lead.check_permission("write")

	existing = donor_of_organisation(lead.organisation_id, lead.lead_name)
	if existing and frappe.db.get_value("Donor", existing, "lead_name") == lead.name:
		return {
			"status": "duplicate",
			"message": _("Donor already exists: {0}").format(existing),
			"donor": existing,
		}

	if lead.lead_stage == CONFIRMED:
		lead.make_or_renew_donor()
	else:
		lead.lead_stage = CONFIRMED
		lead.save()

	if existing:
		return {
			"status": "existing",
			"message": _("Donor already exists for this organisation: {0}").format(existing),
			"donor": existing,
		}

	donor = donor_of_organisation(lead.organisation_id, lead.lead_name)
	return {
		"status": "success",
		"message": _("Donor created from Lead: {0}").format(lead.name),
		"donor": donor,
	}
