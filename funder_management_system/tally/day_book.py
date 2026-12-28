# Copyright (c) 2026, Tech4Good Community and contributors
# For license information, please see license.txt

"""Reads the Day Book that TallyPrime exports as "XML (Data Interchange)".

This module knows Tally's file format and nothing about FMS, so it needs no site to run.
"""

import re
import xml.etree.ElementTree as ET
from collections import OrderedDict
from datetime import datetime
from decimal import Decimal

CHARACTER_REFERENCE = re.compile(r"&#(x[0-9a-fA-F]+|[0-9]+);")
CONTROL_CHARACTERS = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")
NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")


class DayBookError(Exception):
	"""The file cannot be used. The message is written for the person who uploaded it."""


def normalise(name):
	"""Tally treats names as equal regardless of case and extra spaces."""
	return " ".join((name or "").split()).casefold()


def read_day_book(content, allow_empty=False):
	"""Return {"company": str, "vouchers": [voucher, ...]} from the exported file (bytes)."""
	root = _parse(content)
	if root.tag != "ENVELOPE":
		raise DayBookError("This is not a Tally export: it does not start with ENVELOPE.")

	vouchers = OrderedDict()
	for element in root.iter("VOUCHER"):
		voucher = _read_voucher(element)
		if voucher:
			vouchers[voucher["guid"]] = voucher

	if not vouchers and not allow_empty:
		raise DayBookError(
			"No vouchers were found in this file. In Tally, open the Day Book for the period, "
			"choose Export, and set the file format to XML (Data Interchange)."
		)

	return {
		"company": _first_text(root, "SVCURRENTCOMPANY") or _first_text(root, "REMOTECMPNAME"),
		"vouchers": list(vouchers.values()),
	}


def voucher_lines(voucher, cost_category=None):
	"""Net debit per ledger and cost centre of one voucher.

	Tally can split the same amount over several cost categories in parallel, each adding up to
	the full amount. Only `cost_category` is read, so an expense is never counted twice.
	"""
	totals = OrderedDict()

	def add(ledger, cost_centre, debit):
		key = (normalise(ledger), normalise(cost_centre))
		if key in totals:
			totals[key]["debit"] += debit
		else:
			totals[key] = {"ledger": ledger, "cost_centre": cost_centre, "debit": debit}

	for entry in voucher["entries"]:
		remaining = entry["debit"]
		for allocation in entry["allocations"]:
			if cost_category and normalise(allocation["category"]) != normalise(cost_category):
				continue
			add(entry["ledger"], allocation["cost_centre"], allocation["debit"])
			remaining -= allocation["debit"]
		if remaining:
			add(entry["ledger"], "", remaining)

	return [line for line in totals.values() if line["debit"]]


def _parse(content):
	text = _decode(content)
	if "<!DOCTYPE" in text or "<!ENTITY" in text:
		raise DayBookError("This is not a Tally export: it contains a document type declaration.")

	text = re.sub(r"^\s*<\?xml.*?\?>", "", text, count=1, flags=re.S)
	# Tally writes characters that XML does not allow, such as &#4; before "Primary".
	text = CHARACTER_REFERENCE.sub(_keep_valid_reference, text)
	text = CONTROL_CHARACTERS.sub("", text)
	# Fields added by TDL use a UDF: prefix that is not always declared.
	text = re.sub(r"<(/?)UDF:", r"<\1UDF_", text)

	try:
		return ET.fromstring(text.strip())
	except ET.ParseError as e:
		raise DayBookError(f"This file is not a readable Tally XML export ({e}).") from e


def _decode(content):
	if isinstance(content, str):
		return content.lstrip("\ufeff")
	if content.startswith((b"\xff\xfe", b"\xfe\xff")):
		encoding = "utf-16"
	elif content[:4].startswith(b"<\x00"):
		encoding = "utf-16-le"
	elif content[:4].startswith(b"\x00<"):
		encoding = "utf-16-be"
	else:
		encoding = "utf-8-sig"
	try:
		return content.decode(encoding)
	except UnicodeDecodeError:
		return content.decode("cp1252", errors="replace")


def _keep_valid_reference(match):
	value = match.group(1)
	code = int(value[1:], 16) if value[0] == "x" else int(value)
	valid = code in (9, 10, 13) or 0x20 <= code <= 0xD7FF or 0xE000 <= code <= 0xFFFD
	return match.group(0) if valid or 0x10000 <= code <= 0x10FFFF else ""


def _read_voucher(element):
	date = _text(element, "DATE")
	entries = _read_entries(element)
	# Tally can keep a deleted voucher in the books as an empty entry.
	cancelled = _yes(element, "ISCANCELLED") or _yes(element, "ISDELETED")
	if not date and not entries and not cancelled:
		return None

	number = _text(element, "VOUCHERNUMBER")
	guid = _text(element, "GUID") or (element.get("REMOTEID") or "").strip()
	if not guid:
		raise DayBookError(
			f"Voucher {number or '(no number)'} has no Tally ID, so a second import could not "
			"recognise it. Export the Day Book again as XML (Data Interchange)."
		)

	try:
		date = datetime.strptime(date, "%Y%m%d").date()
	except ValueError as e:
		raise DayBookError(f"Voucher {number or guid} has an unreadable date: {date or 'empty'}.") from e

	return {
		"guid": guid,
		"date": date,
		"type": _text(element, "VOUCHERTYPENAME") or element.get("VCHTYPE") or "",
		"number": number,
		"party": _text(element, "PARTYLEDGERNAME"),
		"narration": _text(element, "NARRATION"),
		"cancelled": cancelled,
		"optional": _yes(element, "ISOPTIONAL"),
		"entries": entries,
	}


def _read_entries(voucher):
	"""Accounting vouchers list every ledger in ALLLEDGERENTRIES.LIST. Invoices instead use
	LEDGERENTRIES.LIST, and keep the purchase ledger inside each stock item."""
	entries = _read_ledgers(voucher.findall("ALLLEDGERENTRIES.LIST"))
	if entries:
		return entries

	entries = _read_ledgers(voucher.findall("LEDGERENTRIES.LIST"))
	for tag in ("ALLINVENTORYENTRIES.LIST", "INVENTORYENTRIES.LIST"):
		for item in voucher.findall(tag):
			entries += _read_ledgers(item.findall("ACCOUNTINGALLOCATIONS.LIST"))
	return entries


def _read_ledgers(elements):
	entries = []
	for element in elements:
		ledger = _text(element, "LEDGERNAME")
		if not ledger:  # Tally writes empty lists as placeholders.
			continue
		allocations = []
		for category in element.findall("CATEGORYALLOCATIONS.LIST"):
			for centre in category.findall("COSTCENTREALLOCATIONS.LIST"):
				name = _text(centre, "NAME")
				if name:
					allocations.append(
						{
							"category": _text(category, "CATEGORY"),
							"cost_centre": name,
							"debit": -_amount(_text(centre, "AMOUNT")),
						}
					)
		# In Tally's files a debit is negative and a credit is positive.
		entries.append(
			{"ledger": ledger, "debit": -_amount(_text(element, "AMOUNT")), "allocations": allocations}
		)
	return entries


def _amount(text):
	"""Amount in the company's currency. "-$100.00 @ ₹ 83/$ = -₹ 8300.00" gives -8300.00."""
	text = (text or "").split("=")[-1]
	numbers = NUMBER.findall(text)
	if not numbers:
		return Decimal(0)
	value = Decimal(numbers[-1].replace(",", ""))
	return -value if "-" in text else value


def _text(element, tag):
	return (element.findtext(tag) or "").strip()


def _first_text(root, tag):
	return next((e.text.strip() for e in root.iter(tag) if e.text and e.text.strip()), "")


def _yes(element, tag):
	return _text(element, tag).lower() == "yes"
