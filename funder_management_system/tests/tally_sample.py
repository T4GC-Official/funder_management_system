# Copyright (c) 2026, Tech4Good Community and contributors
# For license information, please see license.txt

"""Builds Day Book files shaped like TallyPrime's "XML (Data Interchange)" export."""

from xml.sax.saxutils import escape

COMPANY = "Sample Trust"
PRIMARY = "Primary Cost Category"


def day_book(*vouchers, company=COMPANY, encoding="utf-16"):
	text = (
		"<ENVELOPE><HEADER><TALLYREQUEST>Import Data</TALLYREQUEST></HEADER><BODY><IMPORTDATA>"
		"<REQUESTDESC><REPORTNAME>All Masters</REPORTNAME><STATICVARIABLES>"
		f"<SVCURRENTCOMPANY>{escape(company)}</SVCURRENTCOMPANY></STATICVARIABLES></REQUESTDESC>"
		f"<REQUESTDATA>{''.join(vouchers)}</REQUESTDATA></IMPORTDATA></BODY></ENVELOPE>"
	)
	return text.encode(encoding)


def voucher(guid, date, entries, number="1", kind="Payment", extra=""):
	"""entries: list of (ledger, debit, cost centres). A negative debit is a credit.
	Cost centres are a list of (name, debit) or (name, debit, category)."""
	ledgers = "".join(_ledger(*entry) for entry in entries)
	return (
		'<TALLYMESSAGE xmlns:UDF="TallyUDF">'
		f'<VOUCHER REMOTEID="{guid}" VCHTYPE="{kind}" ACTION="Create" OBJVIEW="Accounting Voucher View">'
		f"<DATE>{date.replace('-', '')}</DATE><GUID>{guid}</GUID><NARRATION>Being paid &#4; in full</NARRATION>"
		f"<VOUCHERTYPENAME>{kind}</VOUCHERTYPENAME><VOUCHERNUMBER>{number}</VOUCHERNUMBER>"
		f"<PARTYLEDGERNAME>HDFC Bank</PARTYLEDGERNAME>{extra}{ledgers}"
		"<UDF:NOTE.LIST><UDF:NOTE>x</UDF:NOTE></UDF:NOTE.LIST>"
		"<ALLLEDGERENTRIES.LIST>      </ALLLEDGERENTRIES.LIST></VOUCHER></TALLYMESSAGE>"
	)


def _ledger(name, debit, cost_centres=()):
	categories = {}
	for centre in cost_centres:
		centre_name, centre_debit, category = (*centre, PRIMARY)[:3]
		categories.setdefault(category, []).append(
			f"<COSTCENTREALLOCATIONS.LIST><NAME>{escape(centre_name)}</NAME>"
			f"<AMOUNT>{-centre_debit:.2f}</AMOUNT></COSTCENTREALLOCATIONS.LIST>"
		)
	allocations = "".join(
		f"<CATEGORYALLOCATIONS.LIST><CATEGORY>{category}</CATEGORY>{''.join(centres)}</CATEGORYALLOCATIONS.LIST>"
		for category, centres in categories.items()
	)
	return (
		f"<ALLLEDGERENTRIES.LIST><LEDGERNAME>{escape(name)}</LEDGERNAME>"
		f"<ISDEEMEDPOSITIVE>{'Yes' if debit > 0 else 'No'}</ISDEEMEDPOSITIVE>"
		f"<AMOUNT>{-debit:.2f}</AMOUNT>{allocations}</ALLLEDGERENTRIES.LIST>"
	)
