# Copyright (c) 2026, Tech4Good Community and contributors
# For license information, please see license.txt

import gzip
import re
from hashlib import sha256
from io import BytesIO

import frappe
from frappe import _
from frappe.core.doctype.file.file import File
from frappe.model.document import Document
from frappe.utils import flt, fmt_money, formatdate, get_datetime, getdate, now_datetime
from frappe.utils.background_jobs import is_job_enqueued

from funder_management_system.tally.day_book import (
	DayBookError,
	normalise,
	read_day_book,
	voucher_lines,
)
from funder_management_system.tally.expenses import is_fms_voucher
from funder_management_system.utilisation_module.doctype.expense_item.expense_item import (
	create_utilisation_entries,
)
from funder_management_system.utils import (
	ensure_financial_year,
	get_financial_year_for_date,
	get_quarter_for_date,
)

# Every expense saves its whole Utilisation Record again, so records are kept small.
ROWS_PER_UTILISATION_RECORD = 25
# Larger imports run in the background so that the browser request does not time out.
MAX_ROWS_IN_REQUEST = 25
MAX_DAY_BOOK_BYTES = 100 * 1024 * 1024
IMPORT_TIMEOUT = 3600

# What Tally sent and what an import wrote. Saving the form, or a call to the API, never changes these.
TALLY_ROW_FIELDS = (
	"voucher_date",
	"voucher_type",
	"voucher_number",
	"party",
	"narration",
	"tally_guid",
	"line_key",
	"tally_ledger",
	"tally_cost_centre",
	"amount",
	"change_type",
	"previous_expense_item",
	"expense_item",
	"utilisation_record",
	"status",
)
TALLY_FIELDS = (
	"status",
	"source",
	"whole_period",
	"tally_company",
	"tally_company_id",
	"from_date",
	"to_date",
	"error_message",
	"import_started_on",
)

NEW = "New"
CHANGED = "Changed in Tally"
REMOVED = "Removed in Tally"
CANCELLED_IN_FMS = "Cancelled in FMS"
REVERSAL = "Reversal"
MISSING = "Not in Tally"
CANCELS_EXPENSE = (REMOVED, MISSING)

FILE_UPLOAD = "File Upload"


class TallyImport(Document):
	def validate(self):
		# The rows are trusted only when this code has just built them from Tally's own data.
		if not self.flags.day_book_loaded:
			self.keep_tally_values()
		file_changed = self.is_new() or self.has_value_changed("tally_file")
		if self.tally_file and file_changed and not self.flags.day_book_loaded:
			if any(row.status == "Imported" for row in self.rows):
				frappe.throw(_("Expenses were already imported from this file. Create a new Tally Import."))
			self.source = FILE_UPLOAD
			self.whole_period = 0
			self.read_file()
		self.complete_rows()
		self.set_totals()

	def keep_tally_values(self):
		"""Rows come from Tally and are completed by people. Whoever saves this document can
		choose the FMS values and Skip, and nothing else: not an amount, not which expense a
		row replaces, and no row of their own."""
		before = self.get_doc_before_save()
		stored = {row.name: row for row in before.rows} if before else {}
		if {row.name for row in self.rows} != set(stored):
			frappe.throw(_("Rows cannot be added or removed here. Use Read File Again."))
		for row in self.rows:
			for field in TALLY_ROW_FIELDS:
				row.set(field, stored[row.name].get(field))
		if before:
			for field in TALLY_FIELDS:
				self.set(field, before.get(field))

	# ---------------------------------------------------------------- reading the file

	def read_file(self):
		try:
			day_book = read_day_book(get_file_content(self.tally_file))
		except DayBookError as e:
			frappe.throw(str(e), title=_("File Not Read"))
		self.load_day_book(day_book)

	def load_day_book(self, day_book, choices=None):
		"""Rebuild the rows that are not imported yet by comparing Tally with FMS.

		`choices` are values people entered earlier, from `get_earlier_choices`.
		"""
		settings = frappe.get_single("Tally Settings")
		company = day_book["company"] or self.tally_company
		if settings.tally_company and company and normalise(settings.tally_company) != normalise(company):
			frappe.throw(
				_("This file is from the Tally company {0}, but Tally Settings expects {1}.").format(
					frappe.bold(company), frappe.bold(settings.tally_company)
				)
			)

		ledger_map = {normalise(row.tally_ledger): row for row in settings.ledger_mapping}
		# Vouchers that FMS itself sent to Tally are not new expenses.
		vouchers = [voucher for voucher in day_book["vouchers"] if not is_fms_voucher(voucher)]
		guids = [voucher["guid"] for voucher in vouchers]
		imported = get_imported_lines(guids)

		self.set("rows", [row for row in self.rows if row.status == "Imported"])
		self.tally_company = company
		if not self.whole_period:
			self.from_date = min(voucher["date"] for voucher in day_book["vouchers"])
			self.to_date = max(voucher["date"] for voucher in day_book["vouchers"])
		self.already_imported_count = 0
		self.optional_count = 0
		self.error_message = None
		self.status = "Draft"
		left_out = {}

		for voucher in vouchers:
			self.add_voucher(voucher, settings, ledger_map, imported.get(voucher["guid"], {}), left_out)
		if self.whole_period:
			self.add_missing_vouchers(guids)

		self.left_out_ledgers = "\n".join(
			_("{0}: {1} line(s), {2}").format(entry["ledger"], entry["count"], fmt_money(entry["debit"]))
			for entry in sorted(left_out.values(), key=lambda entry: entry["ledger"].lower())
		)
		for row in self.rows:
			if row.status != "Imported":
				apply_earlier_choice(row, (choices or {}).get(row.line_key))

	def add_missing_vouchers(self, guids):
		"""The sync sends every voucher of the period, so an imported one that is absent was
		deleted in Tally. A Tally voucher ID starts with the ID of its company."""
		guids = set(guids)
		for item in frappe.get_all(
			"Expense Item",
			filters={
				"docstatus": ["<", 2],
				"tally_guid": ["like", f"{self.tally_company_id}-%"],
				"tally_date": ["between", [self.from_date, self.to_date]],
			},
			fields=[
				"name",
				"tally_guid",
				"tally_line_key",
				"tally_amount",
				"tally_date",
				"tally_voucher_type",
				"tally_voucher_number",
			],
			order_by="tally_date, name",
		):
			if item.tally_guid in guids:
				continue
			voucher = {
				"guid": item.tally_guid,
				"date": getdate(item.tally_date),
				"type": item.tally_voucher_type,
				"number": item.tally_voucher_number,
				"party": "",
				"narration": "",
			}
			line = {"ledger": "", "cost_centre": "", "debit": item.tally_amount}
			self.append(
				"rows", {**self.make_row(voucher, line, item.tally_line_key, MISSING, item), "skip_row": 1}
			)

	def add_voucher(self, voucher, settings, ledger_map, imported, left_out):
		"""Compare one voucher with what was imported from it before, and list the differences."""
		# A cancelled or optional voucher does not affect the books, so it has no expenses.
		counts = not (voucher["cancelled"] or voucher["optional"])
		if voucher["optional"]:
			self.optional_count += 1

		new_rows, changed_rows, present = [], [], set()
		for line in voucher_lines(voucher, settings.cost_category) if counts else []:
			key = get_line_key(voucher["guid"], line["ledger"], line["cost_centre"])
			previous = imported.get(key)
			mapping = ledger_map.get(normalise(line["ledger"]))

			if line["debit"] < 0:
				if mapping and not mapping.ignore_ledger:
					new_rows.append(self.make_row(voucher, line, key, REVERSAL))
				continue

			if previous and previous.docstatus != 2:
				present.add(key)
				if is_unchanged(previous, voucher, line):
					self.already_imported_count += 1
				else:
					changed_rows.append(self.make_row(voucher, line, key, CHANGED, previous))
			elif (mapping and mapping.ignore_ledger) or not (mapping or line["cost_centre"]):
				entry = left_out.setdefault(
					normalise(line["ledger"]), {"ledger": line["ledger"], "count": 0, "debit": 0}
				)
				entry["count"] += 1
				entry["debit"] += flt(line["debit"])
			elif previous:
				new_rows.append(self.make_row(voucher, line, key, CANCELLED_IN_FMS, previous))
			else:
				new_rows.append(self.make_row(voucher, line, key, NEW))

		removed_rows = [
			self.make_row(
				voucher,
				{"ledger": "", "cost_centre": "", "debit": previous.tally_amount},
				key,
				REMOVED,
				previous,
			)
			for key, previous in imported.items()
			if previous.docstatus != 2 and key not in present
		]

		# When a ledger or cost centre was changed, Tally's old line disappears and a new one
		# appears. Importing only the new one would count the expense twice, so both wait.
		if removed_rows:
			for row in new_rows:
				if row["change_type"] == NEW:
					row["change_type"] = CHANGED

		for row in removed_rows + changed_rows + new_rows:
			row["skip_row"] = 0 if row["change_type"] == NEW else 1
			self.append("rows", row)

	def make_row(self, voucher, line, key, change_type, previous=None):
		return {
			"voucher_date": voucher["date"],
			"voucher_type": voucher["type"],
			"voucher_number": voucher["number"],
			"party": voucher["party"],
			"narration": voucher["narration"],
			"tally_guid": voucher["guid"],
			"line_key": key,
			"tally_ledger": line["ledger"],
			"tally_cost_centre": line["cost_centre"],
			"amount": flt(line["debit"], 2),
			"change_type": change_type,
			"previous_expense_item": previous.name if previous else None,
		}

	# ---------------------------------------------------------------- filling in FMS values

	def complete_rows(self):
		finder = FMSValues()
		for row in self.rows:
			if row.expense_item or row.status == "Imported":
				row.status = "Imported"
				continue

			problems = [] if row.change_type in (*CANCELS_EXPENSE, REVERSAL) else finder.fill(row)
			if row.change_type == REVERSAL:
				problems.append(_("Credit to an expense ledger. Adjust the original expense in FMS by hand."))

			if row.skip_row:
				row.status = "Skipped"
			elif problems:
				row.status = "Review"
			else:
				row.status = "Ready"
			row.message = " ".join([*describe_change(row), *problems])

	def set_totals(self):
		imported = [row for row in self.rows if row.status == "Imported"]
		self.ready_count = sum(row.status == "Ready" for row in self.rows)
		self.review_count = sum(
			row.status == "Review" or (row.status == "Skipped" and row.change_type != NEW)
			for row in self.rows
		)
		self.imported_count = len(imported)
		self.imported_amount = sum(flt(row.amount) for row in imported if row.expense_item)
		if self.status not in ("Importing", "Failed"):
			waiting = any(
				row.status in ("Ready", "Review")
				or (row.status == "Skipped" and row.change_type in (CHANGED, *CANCELS_EXPENSE))
				for row in self.rows
			)
			self.status = "Draft" if not imported else "Partly Imported" if waiting else "Imported"

	# ---------------------------------------------------------------- importing

	def import_ready_rows(self):
		rows = [row for row in self.rows if row.status == "Ready"]
		if not rows:
			frappe.throw(_("There are no rows with status Ready."))
		self.check_changed_vouchers()

		active = get_active_items([row.line_key for row in rows])
		for row in rows:
			item = active.get(row.line_key)
			if item and item != row.previous_expense_item:
				frappe.throw(
					_("Row {0}: this expense was already imported as {1}. Read the file again.").format(
						row.idx, frappe.bold(item)
					)
				)

		for row in rows:
			if row.change_type in (CHANGED, *CANCELS_EXPENSE) and row.previous_expense_item:
				self.cancel_previous(row)

		to_create = [row for row in rows if row.change_type not in CANCELS_EXPENSE]
		for start in range(0, len(to_create), ROWS_PER_UTILISATION_RECORD):
			self.create_expenses(to_create[start : start + ROWS_PER_UTILISATION_RECORD])
		for row in rows:
			row.status = "Imported"
			row.message = None

		self.status = "Draft"
		self.error_message = None
		self.flags.day_book_loaded = True
		self.save()

	def check_changed_vouchers(self):
		"""The old and new lines of a changed voucher only add up when they go in together."""
		chosen, left = {}, set()
		for row in self.rows:
			if row.change_type in (CHANGED, REMOVED) and row.status != "Imported":
				if row.status == "Ready":
					chosen.setdefault(row.tally_guid, row)
				else:
					left.add(row.tally_guid)
		for guid, row in chosen.items():
			if guid in left:
				frappe.throw(
					_(
						"Voucher {0} was changed in Tally. Complete all of its rows and clear Skip on each, "
						"or skip all of them."
					).format(frappe.bold(row.voucher_number or guid))
				)

	def cancel_previous(self, row):
		item = frappe.get_doc("Expense Item", row.previous_expense_item)
		if item.tally_line_key != row.line_key:
			frappe.throw(
				_("Row {0}: {1} did not come from this Tally line. Read the file again.").format(
					row.idx, frappe.bold(item.name)
				)
			)
		if item.docstatus == 0:
			frappe.throw(
				_("Row {0}: {1} is a draft. Submit or delete it, then read the file again.").format(
					row.idx, frappe.bold(item.name)
				)
			)
		if item.docstatus == 1:
			item.cancel()

	def create_expenses(self, rows):
		record = frappe.new_doc("Utilisation Record")
		record.urn = self.get_next_urn()
		for row in rows:
			record.append(
				"utilisation_child_table",
				{
					"donor": row.donor,
					"grant_agreement": row.grant_agreement,
					"grant_agreement_tranche": row.tranche,
					"category": row.budget_category,
					"sub_category": row.budget_sub_category,
					"budget_plan": row.budget_plan,
					"financial_year": ensure_financial_year(row.financial_year),
					"quarters": row.quarter,
					"expense_date": row.voucher_date,
					"expense_title": get_expense_title(row),
					"utilised_amount": row.amount,
					"utilisation_status": "New",
				},
			)
		record.insert()

		result = create_utilisation_entries(record.name)
		if not result.get("status"):
			frappe.throw(_("Nothing was imported. {0}").format(result.get("message")))

		record.reload()
		for row, created in zip(rows, record.utilisation_child_table, strict=True):
			row.expense_item = created.expenditure_record_name
			row.utilisation_record = record.name
			frappe.db.set_value(
				"Expense Item",
				row.expense_item,
				{
					"tally_guid": row.tally_guid,
					"tally_line_key": row.line_key,
					"tally_voucher_type": row.voucher_type,
					"tally_voucher_number": row.voucher_number,
					"tally_amount": row.amount,
					"tally_date": row.voucher_date,
				},
			)

	def get_next_urn(self):
		number = 1
		while frappe.db.exists("Utilisation Record", f"TALLY-{self.name}-{number}"):
			number += 1
		return f"TALLY-{self.name}-{number}"


class DayBookFile(File):
	"""A stored Day Book. FMS does not accept XML uploads in general, because an XML file can
	carry scripts. Here the content was already read as a Day Book and is stored compressed."""

	def validate_file_extension(self):
		pass


class FMSValues:
	"""Finds the grant, budget and period for a Tally line. Values a user chose are kept
	as long as they fit together."""

	def __init__(self):
		settings = frappe.get_single("Tally Settings")
		self.sub_category_by_ledger = {
			normalise(row.tally_ledger): row.budget_sub_category
			for row in settings.ledger_mapping
			if not row.ignore_ledger
		}
		self.grant_by_cost_centre = {
			normalise(row.tally_cost_centre): row.grant_agreement for row in settings.cost_centre_mapping
		}
		self.grants = {
			grant.name: grant
			for grant in frappe.get_all("Grant Agreement", fields=["name", "donor", "grant_name"])
		}
		self.grant_by_name = {}
		for grant in self.grants.values():
			# A grant name used twice cannot tell which grant is meant.
			key = normalise(grant.grant_name)
			self.grant_by_name[key] = None if key in self.grant_by_name else grant.name
		self.grant_by_name.update({normalise(name): name for name in self.grants})

		self.tranches = {}
		for tranche in frappe.get_all(
			"Tranche Details",
			filters={"parenttype": "Grant Agreement"},
			fields=["parent", "tranche_name"],
			order_by="parent, idx",
		):
			self.tranches.setdefault(tranche.parent, []).append(tranche.tranche_name)

		self.categories = dict(
			frappe.get_all("Budget Sub-Category", fields=["name", "budget_category"], as_list=True)
		)
		self.plans = {}
		plan_years = dict(
			frappe.get_all(
				"Budget Plan", filters={"docstatus": 1}, fields=["name", "financial_year"], as_list=True
			)
		)
		for line in frappe.get_all(
			"Budget Breakdown",
			filters={"parenttype": "Budget Plan", "docstatus": 1},
			fields=["parent", "budget_sub_category"],
		):
			if line.parent in plan_years:
				key = (plan_years[line.parent], line.budget_sub_category)
				self.plans.setdefault(key, set()).add(line.parent)

	def fill(self, row):
		"""Complete the row and return what is still missing."""
		problems = []
		row.financial_year = get_financial_year_for_date(row.voucher_date)
		row.quarter = get_quarter_for_date(row.voucher_date)

		row.budget_sub_category = row.budget_sub_category or self.sub_category_by_ledger.get(
			normalise(row.tally_ledger)
		)
		row.budget_category = self.categories.get(row.budget_sub_category)
		if not row.budget_sub_category:
			problems.append(_("Choose a budget sub-category."))

		if not row.grant_agreement and row.tally_cost_centre:
			key = normalise(row.tally_cost_centre)
			row.grant_agreement = self.grant_by_cost_centre.get(key) or self.grant_by_name.get(key)
		grant = self.grants.get(row.grant_agreement)
		row.donor = grant.donor if grant else None
		if not grant:
			problems.append(_("Choose a grant agreement."))
			row.tranche = None
		else:
			tranches = self.tranches.get(grant.name, [])
			if row.tranche not in tranches:
				row.tranche = tranches[0] if len(tranches) == 1 else None
			if not row.tranche:
				problems.append(_("Choose a tranche."))

		if row.budget_sub_category:
			plans = self.plans.get((row.financial_year, row.budget_sub_category), set())
			if row.budget_plan not in plans:
				row.budget_plan = next(iter(plans)) if len(plans) == 1 else None
			if not plans:
				problems.append(
					_("No submitted budget plan for {0} has this sub-category.").format(row.financial_year)
				)
			elif not row.budget_plan:
				problems.append(_("Choose a budget plan."))
		return problems


# -------------------------------------------------------------------- called from the form


@frappe.whitelist(methods=["POST"])
def upload_day_book():
	"""Used by the Attach button. Stores the file only if it is a readable Day Book."""
	if not frappe.has_permission("Tally Import", "create"):
		frappe.has_permission("Tally Import", "write", throw=True)

	content = frappe.local.uploaded_file
	if not content:
		frappe.throw(_("Choose the Day Book file from your computer."))
	try:
		read_day_book(content)
	except DayBookError as e:
		frappe.throw(str(e), title=_("File Not Read"))

	name = re.sub(r"\.xml$", "", frappe.local.uploaded_filename or "DayBook", flags=re.I)
	return store_day_book(name, content)


@frappe.whitelist()
def read_file_again(name: str):
	"""Rebuild the rows, for example after ledgers were mapped in Tally Settings."""
	doc = frappe.get_doc("Tally Import", name)
	doc.check_permission("write")
	check_not_running(doc)
	# The person asked for a fresh start, so values entered here earlier are not kept.
	doc.read_file()
	doc.flags.day_book_loaded = True
	doc.save()


@frappe.whitelist()
def fill_rows(name: str, rows: str | list, values: str | dict, remember: int = 0):
	"""Set the same FMS values on the chosen rows, and optionally keep the matches."""
	doc = frappe.get_doc("Tally Import", name)
	doc.check_permission("write")
	check_not_running(doc)

	rows = set(frappe.parse_json(rows))
	values = {
		field: value
		for field, value in frappe.parse_json(values).items()
		if value and field in ("budget_sub_category", "grant_agreement", "tranche", "budget_plan")
	}
	chosen = [row for row in doc.rows if row.name in rows and row.status != "Imported"]
	for row in chosen:
		row.update(values)

	if frappe.utils.cint(remember):
		remember_matches(chosen, values)
	doc.save()


@frappe.whitelist()
def get_tranches(grant_agreement: str):
	frappe.get_doc("Grant Agreement", grant_agreement).check_permission("read")
	return frappe.get_all(
		"Tranche Details",
		filters={"parent": grant_agreement, "parenttype": "Grant Agreement"},
		pluck="tranche_name",
		order_by="idx",
	)


@frappe.whitelist()
def start_import(name: str):
	"""Create submitted Expense Items for every Ready row. Either all of them are created or none."""
	doc = frappe.get_doc("Tally Import", name, for_update=True)
	doc.check_permission("write")
	frappe.has_permission("Utilisation Record", "create", throw=True)
	check_not_running(doc)

	if doc.ready_count <= MAX_ROWS_IN_REQUEST:
		doc.import_ready_rows()
		return {"background": False}

	doc.db_set({"status": "Importing", "error_message": None, "import_started_on": now_datetime()})
	frappe.enqueue(
		"funder_management_system.utilisation_module.doctype.tally_import.tally_import.import_in_background",
		queue="long",
		timeout=IMPORT_TIMEOUT,
		job_id=get_import_job_id(doc.name),
		enqueue_after_commit=True,
		name=doc.name,
	)
	return {"background": True}


@frappe.whitelist()
def check_import(name: str):
	"""Used by the form while an import runs. Frees an import whose background job was lost."""
	doc = frappe.get_doc("Tally Import", name, for_update=True)
	doc.check_permission("write")
	check_not_running(doc)
	return doc.status


def import_in_background(name):
	try:
		doc = frappe.get_doc("Tally Import", name, for_update=True)
		doc.import_ready_rows()
	except Exception as e:
		frappe.db.rollback()
		frappe.log_error(frappe.get_traceback(), f"Tally Import failed: {name}")
		frappe.db.set_value(
			"Tally Import",
			name,
			{"status": "Failed", "error_message": frappe.utils.strip_html(str(e))[:500]},
		)
	# The job commits when it ends, and the form reloads only after that.
	frappe.publish_realtime(
		"tally_import_finished", {"name": name}, user=frappe.session.user, after_commit=True
	)


# -------------------------------------------------------------------- helpers


def get_import_job_id(name):
	return f"tally_import::{name}"


def is_import_running(doc):
	if doc.status != "Importing":
		return False
	started = doc.import_started_on and get_datetime(doc.import_started_on)
	if not started:
		return False
	age = (now_datetime() - started).total_seconds()
	if age > IMPORT_TIMEOUT + 300:
		return False
	# The job is queued when the request that started it ends, so a young import counts as running.
	return age < 120 or is_job_enqueued(get_import_job_id(doc.name))


def check_not_running(doc):
	"""Refuse while the import runs. If its job was lost, for example when the server was
	restarted, free the document: an import writes everything at its end, so one that
	stopped has imported nothing."""
	if doc.status != "Importing":
		return
	if is_import_running(doc):
		frappe.throw(_("This import is still running."))
	doc.db_set(
		{
			"status": "Failed",
			"error_message": _(
				"The import stopped before it finished. Nothing was imported. Start it again."
			),
		}
	)


def remember_matches(rows, values):
	settings = frappe.get_single("Tally Settings")
	settings.check_permission("write")

	def remember(table, tally_field, tally_name, fms_field):
		existing = next(
			(row for row in settings.get(table) if normalise(row.get(tally_field)) == normalise(tally_name)),
			None,
		)
		(existing or settings.append(table, {tally_field: tally_name})).set(fms_field, values[fms_field])

	for row in rows:
		if row.tally_ledger and values.get("budget_sub_category"):
			remember("ledger_mapping", "tally_ledger", row.tally_ledger, "budget_sub_category")
		if row.tally_cost_centre and values.get("grant_agreement"):
			remember("cost_centre_mapping", "tally_cost_centre", row.tally_cost_centre, "grant_agreement")
	settings.save()


def store_day_book(name, content, **attached_to):
	file = DayBookFile(
		{
			"doctype": "File",
			"file_name": f"{name}.xml.gz",
			"content": gzip.compress(content),
			"is_private": 1,
			**attached_to,
		}
	)
	file.insert(ignore_permissions=True)
	return file


def get_file_content(file_url):
	for name in frappe.get_all("File", filters={"file_url": file_url}, pluck="name"):
		file = frappe.get_doc("File", name)
		if file.has_permission("read"):
			content = file.get_content()
			if isinstance(content, bytes) and content.startswith(b"\x1f\x8b"):
				return decompress(content)
			return content
	frappe.throw(_("The Tally file was not found. Attach it again."))


def decompress(content):
	with gzip.GzipFile(fileobj=BytesIO(content)) as f:
		content = f.read(MAX_DAY_BOOK_BYTES + 1)
	if len(content) > MAX_DAY_BOOK_BYTES:
		frappe.throw(_("This file is too large. Export a shorter period from Tally."))
	return content


def get_line_key(guid, ledger, cost_centre):
	"""Same voucher, ledger and cost centre give the same key every time the file is exported."""
	return sha256("\n".join([guid, normalise(ledger), normalise(cost_centre)]).encode()).hexdigest()


def get_imported_lines(guids):
	"""Expense Items created from these vouchers: {guid: {line key: latest item}}.

	An active item wins over a cancelled one, because an amended item keeps the same key.
	"""
	found = {}
	if not guids:
		return found
	for item in frappe.get_all(
		"Expense Item",
		filters={"tally_guid": ["in", guids]},
		fields=["name", "docstatus", "tally_guid", "tally_line_key", "tally_amount", "tally_date"],
		order_by="creation",
	):
		lines = found.setdefault(item.tally_guid, {})
		known = lines.get(item.tally_line_key)
		if not known or known.docstatus == 2 or item.docstatus != 2:
			lines[item.tally_line_key] = item
	return found


def get_earlier_choices(line_keys):
	"""What people last chose for these Tally lines and have not imported: {line key: row}."""
	if not line_keys:
		return {}
	rows = frappe.get_all(
		"Tally Import Row",
		filters={"line_key": ["in", line_keys], "status": ["!=", "Imported"]},
		fields=[
			"line_key",
			"change_type",
			"amount",
			"skip_row",
			"budget_sub_category",
			"grant_agreement",
			"tranche",
			"budget_plan",
		],
		order_by="modified",
	)
	return {row.line_key: row for row in rows}


def apply_earlier_choice(row, choice):
	if not choice:
		return
	for field in ("budget_sub_category", "grant_agreement", "tranche", "budget_plan"):
		row.set(field, choice.get(field))
	# Skip was decided for this exact change. After another change in Tally it is asked again.
	if choice.change_type == row.change_type and flt(choice.amount, 2) == flt(row.amount, 2):
		row.skip_row = choice.skip_row


def get_active_items(line_keys):
	"""Read with a lock, so two people importing the same voucher cannot both succeed."""
	return dict(
		frappe.db.sql(
			"""
			SELECT tally_line_key, name
			FROM `tabExpense Item`
			WHERE tally_line_key IN %s AND docstatus < 2
			FOR UPDATE
			""",
			(tuple(line_keys),),
		)
	)


def is_unchanged(item, voucher, line):
	return flt(item.tally_amount, 2) == flt(line["debit"], 2) and getdate(item.tally_date) == voucher["date"]


def describe_change(row):
	if row.change_type == CHANGED and row.previous_expense_item:
		before = frappe.db.get_value(
			"Expense Item", row.previous_expense_item, ["tally_amount", "tally_date"], as_dict=True
		)
		if before:
			return [
				_("Changed in Tally: was {0} on {1}. Clear Skip to replace {2}.").format(
					fmt_money(before.tally_amount), formatdate(before.tally_date), row.previous_expense_item
				)
			]
	if row.change_type == CHANGED:
		return [_("New line on a voucher that was changed in Tally. Clear Skip on all rows of this voucher.")]
	if row.change_type == REMOVED:
		return [
			_("No longer in this Tally voucher. Clear Skip to cancel {0}.").format(row.previous_expense_item)
		]
	if row.change_type == MISSING:
		return [
			_("Deleted in Tally, or moved to a date outside this period. Clear Skip to cancel {0}.").format(
				row.previous_expense_item
			)
		]
	if row.change_type == CANCELLED_IN_FMS:
		return [
			_("{0} was cancelled in FMS. Clear Skip to import it again.").format(row.previous_expense_item)
		]
	return []


def get_expense_title(row):
	title = f"{row.voucher_type} {row.voucher_number or ''} - {row.tally_ledger}"
	# The title becomes part of the Expense Item's ID, which has a length limit.
	return " ".join(re.sub(r"[<>{}#]", " ", title).split())[:100]
