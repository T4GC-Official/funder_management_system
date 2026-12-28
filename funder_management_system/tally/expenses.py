# Copyright (c) 2026, Tech4Good Community and contributors
# For license information, please see license.txt

"""Sends FMS expenses to Tally as Journal vouchers.

Each submitted Expense Item becomes one Journal: the expense ledger of its budget
sub-category is debited, with the grant as cost centre, and one clearing ledger is credited.
An expense that is cancelled after it was sent is followed by a Journal that reverses it.
An amended expense is a cancelled one plus a new one, so it needs nothing of its own.

Tally is not trusted to notice a voucher it already has. FMS keeps a Tally Sent Voucher for
every voucher it hands out, and offers a voucher again only until it is marked as sent.
"""

import hashlib
import xml.etree.ElementTree as ET
from html import unescape

import frappe
from frappe import _
from frappe.query_builder.functions import Coalesce, Count
from frappe.utils import cint, flt, getdate, now_datetime

from funder_management_system.tally.day_book import normalise

VOUCHER_TYPE = "Journal"
VOUCHER_VIEW = "Accounting Voucher View"
REMOTE_ID_PREFIX = "fms-"
# Every voucher made here carries this text in its narration. The connector looks for it in
# Tally before it creates a voucher, and the import from Tally leaves such vouchers out.
MARKER = "(FMS expense "
FILE_LIMIT = 1000
CALL_LIMIT = 200
SOURCES = {"file": "File", "connector": "Tally Connector"}
LOG = "Tally Sent Voucher"
VOUCHER_FIELDS = (
	"expense_item",
	"entry_type",
	"expense_title",
	"voucher_date",
	"amount",
	"tally_ledger",
	"cost_centre",
	"cost_category",
	"clearing_ledger",
	"narration",
)


def check_permission(kind="create"):
	if not frappe.has_permission(LOG, kind):
		frappe.throw(_("This FMS user may not send expenses to Tally."), frappe.PermissionError)


# ---------------------------------------------------------------- for the connector


@frappe.whitelist(methods=["POST"])
def list_expenses(company: str = "", limit: int = CALL_LIMIT):
	"""Vouchers that Tally does not have yet, each as a request that Tally can import."""
	check_permission()
	settings = frappe.get_single("Tally Settings")
	company = check_company(settings, company)
	limit = min(cint(limit) or CALL_LIMIT, CALL_LIMIT)
	batch, vouchers, remaining = offer(settings, "connector", limit)
	return {
		"send_from": settings.send_expenses_from,
		"batch": batch,
		"remaining": remaining,
		"vouchers": [
			{
				"key": voucher["voucher_key"],
				"kind": voucher["entry_type"],
				"date": str(voucher["voucher_date"]),
				"amount": flt(voucher["amount"], 2),
				"marker": get_marker(voucher["expense_item"], voucher["entry_type"]),
				"xml": build_vouchers_xml([voucher], company, as_text=True),
			}
			for voucher in vouchers
		],
	}


@frappe.whitelist(methods=["POST"])
def mark_expenses_sent(keys: str | list):
	"""Called after Tally confirmed each of these vouchers. Others stay as they are."""
	check_permission()
	keys = frappe.parse_json(keys) if isinstance(keys, str) else keys
	if not isinstance(keys, list) or not all(isinstance(key, str) for key in keys):
		frappe.throw(_("The list of vouchers is not valid."))
	return {"marked": mark_sent({"name": ["in", keys]}) if keys else 0}


# ---------------------------------------------------------------- for the file


@frappe.whitelist()
def get_feed_status():
	"""For the Tally Settings form. Someone who may not see the sent vouchers learns nothing."""
	if not frappe.has_permission(LOG, "read"):
		return {"can_send": False}
	settings = frappe.get_single("Tally Settings")
	return {
		"can_send": bool(frappe.has_permission(LOG, "create")),
		"send_from": settings.send_expenses_from,
		"waiting": count_pending(settings),
		"without_sub_category": count_without_sub_category(settings),
		"open_download": get_open_download(),
	}


@frappe.whitelist(methods=["POST"])
def prepare_expense_file():
	"""Set aside the vouchers of the next file. A file that was downloaded and not answered
	for comes first: importing its vouchers a second time would double them in Tally."""
	check_permission()
	settings = frappe.get_single("Tally Settings")
	open_download = get_open_download()
	if open_download:
		return {"open_download": open_download}
	batch, vouchers, remaining = offer(settings, "file", FILE_LIMIT)
	return {
		"send_from": settings.send_expenses_from,
		"batch": batch,
		"remaining": remaining,
		"download": summarise(vouchers) if vouchers else None,
	}


@frappe.whitelist()
def download_expenses(batch: str):
	check_permission()
	vouchers = frappe.get_all(
		LOG,
		filters={"batch": batch, "sent_through": SOURCES["file"]},
		fields=["name as voucher_key", *VOUCHER_FIELDS],
		order_by="voucher_date, creation, name",
	)
	if not vouchers:
		frappe.throw(_("This download is no longer available. Start a new one."))
	settings = frappe.get_single("Tally Settings")
	frappe.response["filename"] = f"FMS-Expenses-for-Tally-{frappe.utils.nowdate()}-{batch}.xml"
	frappe.response["filecontent"] = build_vouchers_xml(vouchers, settings.tally_company or "")
	frappe.response["type"] = "download"


@frappe.whitelist(methods=["POST"])
def mark_batch_sent(batch: str):
	"""Tally imported the file."""
	check_permission()
	return {"marked": mark_sent({"batch": batch, "sent_through": SOURCES["file"]})}


@frappe.whitelist(methods=["POST"])
def discard_batch(batch: str):
	"""The file was not imported in Tally. Its vouchers go into the next file."""
	check_permission()
	names = frappe.get_all(
		LOG, filters={"batch": batch, "sent_through": SOURCES["file"], "status": "Offered"}, pluck="name"
	)
	for name in names:
		frappe.delete_doc(LOG, name, ignore_permissions=True, force=True)
	return {"discarded": len(names)}


def get_open_download():
	rows = frappe.get_all(
		LOG,
		filters={"status": "Offered", "sent_through": SOURCES["file"]},
		fields=["batch", "entry_type", "amount", "offered_on"],
		order_by="offered_on",
	)
	if not rows:
		return None
	batch = rows[0].batch
	rows = [row for row in rows if row.batch == batch]
	return {"batch": batch, "offered_on": rows[0].offered_on, **summarise(rows)}


def summarise(vouchers):
	expenses = [v for v in vouchers if v["entry_type"] == "Expense"]
	reversals = [v for v in vouchers if v["entry_type"] == "Reversal"]
	return {
		"count": len(vouchers),
		"expenses": len(expenses),
		"expense_amount": flt(sum(flt(v["amount"]) for v in expenses), 2),
		"reversals": len(reversals),
		"reversal_amount": flt(sum(flt(v["amount"]) for v in reversals), 2),
	}


# ---------------------------------------------------------------- what is waiting


def get_marker(expense_item, entry_type):
	return f"{MARKER}{expense_item}{', cancelled' if entry_type == 'Reversal' else ''})"


def get_narration(voucher):
	"""The title of the expense, then the marker with the ID of the expense exactly as FMS
	holds it. FMS stores text that looks like HTML in escaped form, so the title is turned
	back into what the person typed."""
	title = unescape(voucher["expense_title"] or "")
	marker = get_marker(voucher["expense_item"], voucher["entry_type"])
	if voucher["entry_type"] == "Reversal":
		return _("Reversal of {0} {1}").format(title, marker)
	return f"{title} {marker}"


def is_fms_voucher(voucher):
	"""True for a voucher read from Tally that FMS itself sent there."""
	return MARKER in (voucher.get("narration") or "") or (voucher.get("guid") or "").startswith(
		REMOTE_ID_PREFIX
	)


def get_key(expense_item, entry_type):
	return hashlib.sha256(f"{expense_item}|{entry_type}".encode()).hexdigest()[:24]


def check_company(settings, company):
	expected = settings.tally_company or ""
	if expected and company and normalise(expected) != normalise(company):
		frappe.throw(
			_("FMS expects the Tally company {0}, but {1} is open.").format(
				frappe.bold(expected), frappe.bold(company)
			)
		)
	return company or expected


def _new_expenses(settings):
	"""Submitted expenses from the start date on that were entered in FMS and are not in Tally."""
	item, log = frappe.qb.DocType("Expense Item"), frappe.qb.DocType(LOG)
	return (
		frappe.qb.from_(item)
		.left_join(log)
		.on((log.expense_item == item.name) & (log.entry_type == "Expense") & (log.status == "Sent"))
		.where(item.docstatus == 1)
		.where(item.expense_date >= settings.send_expenses_from)
		.where(Coalesce(item.tally_guid, "") == "")
		.where(log.name.isnull())
	), item


def _reversals():
	"""Vouchers in Tally whose expense was cancelled, or cancelled and deleted, since."""
	item = frappe.qb.DocType("Expense Item")
	sent, reversal = frappe.qb.DocType(LOG).as_("sent"), frappe.qb.DocType(LOG).as_("reversal")
	return (
		frappe.qb.from_(sent)
		.left_join(item)
		.on(item.name == sent.expense_item)
		.left_join(reversal)
		.on(
			(reversal.expense_item == sent.expense_item)
			& (reversal.entry_type == "Reversal")
			& (reversal.status == "Sent")
		)
		.where((sent.entry_type == "Expense") & (sent.status == "Sent"))
		.where(reversal.name.isnull())
		.where(item.name.isnull() | (item.docstatus == 2))
	), sent


def count_pending(settings):
	if not settings.send_expenses_from:
		return 0
	expenses, item = _new_expenses(settings)
	expenses = expenses.where(Coalesce(item.sub_category, "") != "")
	reversals, _sent = _reversals()
	return expenses.select(Count("*")).run()[0][0] + reversals.select(Count("*")).run()[0][0]


def count_without_sub_category(settings):
	if not settings.send_expenses_from:
		return 0
	expenses, item = _new_expenses(settings)
	return expenses.where(Coalesce(item.sub_category, "") == "").select(Count("*")).run()[0][0]


def get_pending(settings, limit):
	"""The next vouchers for Tally. Nothing is sent before a start date is set: the books may
	already hold the expenses of earlier months."""
	if not settings.send_expenses_from:
		return []

	# Reversals first: they correct what Tally already holds. A reversal repeats what was sent,
	# even when the settings have changed since.
	vouchers = []
	reversals, sent = _reversals()
	for row in (
		reversals.select(*[sent[field] for field in VOUCHER_FIELDS])
		.orderby(sent.voucher_date)
		.orderby(sent.name)
		.limit(limit)
		.run(as_dict=True)
	):
		row.update({"voucher_key": get_key(row.expense_item, "Reversal"), "entry_type": "Reversal"})
		row.narration = get_narration(row)
		vouchers.append(row)
	if len(vouchers) >= limit:
		return vouchers

	names = get_names(settings)
	expenses, item = _new_expenses(settings)
	for row in (
		expenses.where(Coalesce(item.sub_category, "") != "")
		.select(
			item.name,
			item.expense_title,
			item.expense_date,
			item.utilised_amount,
			item.sub_category,
			item.grant_agreement,
		)
		.orderby(item.expense_date)
		.orderby(item.name)
		.limit(limit - len(vouchers))
		.run(as_dict=True)
	):
		voucher = {
			"voucher_key": get_key(row.name, "Expense"),
			"expense_item": row.name,
			"entry_type": "Expense",
			"expense_title": row.expense_title,
			"voucher_date": row.expense_date,
			"amount": flt(row.utilised_amount, 2),
			"tally_ledger": names["ledgers"].get(row.sub_category) or row.sub_category,
			"cost_centre": names["cost_centres"].get(row.grant_agreement) or row.grant_agreement or "",
			"cost_category": names["cost_category"],
			"clearing_ledger": names["clearing_ledger"],
		}
		voucher["narration"] = get_narration(voucher)
		vouchers.append(voucher)
	return vouchers


def get_names(settings):
	"""How Tally calls each budget sub-category and each grant."""
	ledgers = {
		row.name: row.budget_sub_category
		for row in frappe.get_all("Budget Sub-Category", fields=["name", "budget_sub_category"])
	}
	mapped = {}
	for row in settings.ledger_mapping:
		if row.budget_sub_category and not row.ignore_ledger:
			# Several Tally ledgers may belong to one sub-category. The first one receives.
			mapped.setdefault(row.budget_sub_category, row.tally_ledger)
	ledgers.update(mapped)
	cost_centres = {}
	for row in settings.cost_centre_mapping:
		cost_centres.setdefault(row.grant_agreement, row.tally_cost_centre)
	return {
		"ledgers": ledgers,
		"cost_centres": cost_centres,
		"cost_category": settings.cost_category or "Primary Cost Category",
		"clearing_ledger": settings.clearing_ledger or "FMS Expenses Payable",
	}


def get_expense_ledgers(settings):
	"""The expense ledgers that vouchers will name, for the masters."""
	if not settings.send_expenses_from:
		return []
	item = frappe.qb.DocType("Expense Item")
	used = (
		frappe.qb.from_(item)
		.select(item.sub_category)
		.distinct()
		.where(item.docstatus == 1)
		.where(item.expense_date >= settings.send_expenses_from)
		.where(Coalesce(item.tally_guid, "") == "")
		.where(Coalesce(item.sub_category, "") != "")
		.run(pluck=True)
	)
	ledgers = get_names(settings)["ledgers"]
	return sorted({ledgers.get(sub_category) or sub_category for sub_category in used})


# ---------------------------------------------------------------- what was handed out


def offer(settings, source, limit):
	total = count_pending(settings)
	vouchers = get_pending(settings, limit)
	if not vouchers:
		return None, [], 0
	batch = frappe.generate_hash(length=10)
	now = now_datetime()
	for voucher in vouchers:
		name = voucher["voucher_key"]
		doc = frappe.get_doc(LOG, name) if frappe.db.exists(LOG, name) else frappe.new_doc(LOG)
		doc.update({field: voucher[field] for field in VOUCHER_FIELDS})
		doc.update(
			{
				"voucher_key": name,
				"status": "Offered",
				"batch": batch,
				"sent_through": SOURCES[source],
				"offered_on": now,
			}
		)
		doc.flags.from_feed = True
		doc.save(ignore_permissions=True)
	return batch, vouchers, max(total - len(vouchers), 0)


def mark_sent(filters):
	"""Only what FMS handed out and has not yet marked can be marked."""
	names = frappe.get_all(LOG, filters={**filters, "status": "Offered"}, pluck="name")
	now = now_datetime()
	for name in names:
		doc = frappe.get_doc(LOG, name)
		doc.update({"status": "Sent", "sent_on": now})
		doc.flags.from_feed = True
		doc.save(ignore_permissions=True)
	return len(names)


# ---------------------------------------------------------------- the vouchers


def build_vouchers_xml(vouchers, company="", as_text=False):
	"""A request in the format TallyPrime itself exports vouchers in."""
	envelope = ET.Element("ENVELOPE")
	ET.SubElement(ET.SubElement(envelope, "HEADER"), "TALLYREQUEST").text = "Import Data"
	import_data = ET.SubElement(ET.SubElement(envelope, "BODY"), "IMPORTDATA")
	description = ET.SubElement(import_data, "REQUESTDESC")
	ET.SubElement(description, "REPORTNAME").text = "Vouchers"
	if company:
		variables = ET.SubElement(description, "STATICVARIABLES")
		ET.SubElement(variables, "SVCURRENTCOMPANY").text = company
	data = ET.SubElement(import_data, "REQUESTDATA")
	for voucher in vouchers:
		_add_voucher(data, voucher)
	if as_text:
		return ET.tostring(envelope, encoding="unicode")
	# Tally stores Hindi names and the rupee sign correctly only from UTF-16.
	return ET.tostring(envelope, encoding="utf-16", xml_declaration=True)


def _add_voucher(data, voucher):
	date = getdate(voucher["voucher_date"]).strftime("%Y%m%d")
	amount = flt(voucher["amount"], 2)
	message = ET.SubElement(data, "TALLYMESSAGE", {"xmlns:UDF": "TallyUDF"})
	node = ET.SubElement(
		message,
		"VOUCHER",
		REMOTEID=REMOTE_ID_PREFIX + voucher["voucher_key"],
		VCHTYPE=VOUCHER_TYPE,
		ACTION="Create",
		OBJVIEW=VOUCHER_VIEW,
	)
	for tag, text in (
		("DATE", date),
		# Built here and not taken from a stored record, so that every way of sending a
		# voucher writes the same text.
		("NARRATION", get_narration(voucher)),
		("VOUCHERTYPENAME", VOUCHER_TYPE),
		("PERSISTEDVIEW", VOUCHER_VIEW),
		("EFFECTIVEDATE", date),
	):
		ET.SubElement(node, tag).text = text

	expense = (voucher["tally_ledger"], voucher["cost_category"], voucher["cost_centre"])
	clearing = (voucher["clearing_ledger"], None, None)
	# Tally lists the debited ledger first.
	debit, credit = (clearing, expense) if voucher["entry_type"] == "Reversal" else (expense, clearing)
	_add_line(node, *debit, amount, is_debit=True)
	_add_line(node, *credit, amount, is_debit=False)


def _add_line(node, ledger, category, cost_centre, amount, is_debit):
	"""Tally writes a debit as a negative amount with ISDEEMEDPOSITIVE Yes."""
	positive = "Yes" if is_debit else "No"
	signed = f"{-amount if is_debit else amount:.2f}"
	line = ET.SubElement(node, "ALLLEDGERENTRIES.LIST")
	ET.SubElement(line, "LEDGERNAME").text = ledger
	ET.SubElement(line, "ISDEEMEDPOSITIVE").text = positive
	ET.SubElement(line, "ISPARTYLEDGER").text = "No"
	ET.SubElement(line, "ISLASTDEEMEDPOSITIVE").text = positive
	ET.SubElement(line, "AMOUNT").text = signed
	if cost_centre:
		allocation = ET.SubElement(line, "CATEGORYALLOCATIONS.LIST")
		ET.SubElement(allocation, "CATEGORY").text = category
		ET.SubElement(allocation, "ISDEEMEDPOSITIVE").text = positive
		centre = ET.SubElement(allocation, "COSTCENTREALLOCATIONS.LIST")
		ET.SubElement(centre, "NAME").text = cost_centre
		ET.SubElement(centre, "AMOUNT").text = signed
