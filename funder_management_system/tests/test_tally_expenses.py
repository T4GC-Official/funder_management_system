# Copyright (c) 2026, Tech4Good Community and contributors
# For license information, please see license.txt

import gzip
import json
import xml.etree.ElementTree as ET
from decimal import Decimal
from pathlib import Path

import frappe

from funder_management_system.tally.day_book import _parse, read_day_book, voucher_lines
from funder_management_system.tally.expenses import (
	LOG,
	build_vouchers_xml,
	discard_batch,
	download_expenses,
	get_feed_status,
	get_key,
	get_pending,
	list_expenses,
	mark_batch_sent,
	mark_expenses_sent,
	prepare_expense_file,
)
from funder_management_system.tally.masters import build_masters_xml, list_masters
from funder_management_system.tests.compat import IntegrationTestCase
from funder_management_system.tests.tally_sample import COMPANY
from funder_management_system.tests.test_logic_fixes import (
	amend,
	expense_items,
	make_budget_plan,
	make_category,
	make_donor,
	make_fy,
	make_grant,
	make_utilisation,
	random_fy_start_year,
	uid,
)

EXTRA_TEST_RECORD_DEPENDENCIES = []
IGNORE_TEST_RECORD_DEPENDENCIES = []

CLEARING = "FMS Expenses Payable"
CATEGORY = "Primary Cost Category"


def paths(element, prefix=""):
	"""Every tag of a voucher with the tags above it, like VOUCHER/ALLLEDGERENTRIES.LIST/AMOUNT."""
	here = f"{prefix}/{element.tag}" if prefix else element.tag
	found = {here}
	for child in element:
		found |= paths(child, here)
	return found


class TestExpensesToTally(IntegrationTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		self.year = random_fy_start_year()
		self.fy = make_fy(self.year)
		self.grant = make_grant(make_donor(), self.year, total=100000, tranches=[{"tranche_amount": 50000}])
		self.category, (self.sub, self.other_sub) = make_category(("Travel", "Rent"))
		self.plan = make_budget_plan(
			self.fy,
			[(self.category.name, sub.name, 100, 100, 100, 100) for sub in (self.sub, self.other_sub)],
		)
		self.ledger = f"Travel & Stay {uid()}"
		frappe.db.delete(LOG)
		# Expenses that earlier test runs left behind are not part of this test.
		frappe.db.set_value(
			"Expense Item",
			{"docstatus": 1, "expense_date": [">=", f"{self.year}-04-01"], "tally_guid": ["is", "not set"]},
			"tally_guid",
			"left by another test",
		)
		self.settings = frappe.get_single("Tally Settings")
		self.settings.update(
			{
				"tally_company": COMPANY,
				"cost_category": CATEGORY,
				"send_expenses_from": f"{self.year}-04-01",
				"clearing_ledger": CLEARING,
			}
		)
		self.settings.set("cost_centre_mapping", [])
		self.settings.set(
			"ledger_mapping", [{"tally_ledger": self.ledger, "budget_sub_category": self.sub.name}]
		)
		self.settings.save()
		self.items = []

	def tearDown(self):
		frappe.set_user("Administrator")

	def expenses(self, *amounts, sub=None, title="Bus & taxi ₹"):
		urn = make_utilisation(
			self.grant,
			self.plan,
			self.category.name,
			(sub or self.sub).name,
			[(f"{title} {uid()}", amount) for amount in amounts],
		)
		items = expense_items(urn, docstatus=1)
		self.items += items
		return items

	def mine(self, vouchers, field="expense_item"):
		"""Other tests leave expenses behind, so only the vouchers of this test are compared."""
		keys = {get_key(item, kind) for item in self.items for kind in ("Expense", "Reversal")}
		return [v for v in vouchers if v.get("voucher_key", v.get("key")) in keys]

	def pending(self):
		return self.mine(get_pending(frappe.get_single("Tally Settings"), 1000))

	def send(self):
		"""What the connector does: fetch, import in Tally, tell FMS."""
		vouchers = self.mine(list_expenses(company=COMPANY)["vouchers"])
		mark_expenses_sent([v["key"] for v in vouchers])
		return vouchers

	def lines(self, content):
		return [
			(line["ledger"], line["cost_centre"], line["debit"])
			for voucher in read_day_book(content)["vouchers"]
			for line in voucher_lines(voucher, CATEGORY)
		]

	# ---------------------------------------------------------------- the voucher

	def test_voucher_reads_back_as_the_expense(self):
		first, second = self.expenses(1000.5, 250)
		vouchers = self.pending()
		self.assertEqual([v["expense_item"] for v in vouchers], sorted([first, second]))

		content = build_vouchers_xml(vouchers, COMPANY)
		book = read_day_book(content)
		self.assertEqual(book["company"], COMPANY)
		by_item = {v["expense_item"]: v for v in vouchers}
		for voucher in book["vouchers"]:
			item = next(name for name in (first, second) if f"(FMS expense {name})" in voucher["narration"])
			amount = Decimal(str(by_item[item]["amount"]))
			self.assertEqual((voucher["type"], str(voucher["date"])), ("Journal", f"{self.year}-04-01"))
			self.assertEqual(voucher["guid"], "fms-" + get_key(item, "Expense"))
			self.assertEqual(
				[(x["ledger"], x["cost_centre"], x["debit"]) for x in voucher_lines(voucher, CATEGORY)],
				[(self.ledger, self.grant.name, amount), (CLEARING, "", -amount)],
			)
		self.assertEqual(
			sorted(Decimal(str(v["amount"])) for v in vouchers), [Decimal("250"), Decimal("1000.5")]
		)

	def test_voucher_uses_only_what_tally_itself_writes(self):
		"""Every tag, in its place, also occurs in a Journal that TallyPrime 7.2.1 exported."""
		sample = gzip.decompress(
			(Path(__file__).parent / "data" / "tallyprime-7.2.1-daybook.xml.gz").read_bytes()
		)
		journal = next(v for v in _parse(sample).iter("VOUCHER") if v.get("VCHTYPE") == "Journal")
		self.expenses(40)
		made = ET.fromstring(build_vouchers_xml(self.pending(), COMPANY).decode("utf-16"))
		(voucher,) = made.iter("VOUCHER")
		self.assertEqual(paths(voucher) - paths(journal), set())
		self.assertEqual(set(voucher.keys()) - set(journal.keys()), set())
		for name in ("VCHTYPE", "ACTION", "OBJVIEW"):
			self.assertEqual(voucher.get(name), journal.get(name))
		# The debit is written like Tally writes it: negative, and "deemed positive".
		debit, sample_debit = (v.find("ALLLEDGERENTRIES.LIST") for v in (voucher, journal))
		self.assertEqual(debit.findtext("ISDEEMEDPOSITIVE"), sample_debit.findtext("ISDEEMEDPOSITIVE"))
		self.assertTrue(debit.findtext("AMOUNT").startswith("-"))
		self.assertTrue(sample_debit.findtext("AMOUNT").startswith("-"))

	def test_file_and_connector_write_the_same_narration(self):
		"""The connector finds a voucher in Tally by this text, whichever way it got there."""
		(item,) = self.expenses(100, title="Fee <June> & lunch")
		title = frappe.db.get_value("Expense Item", item, "expense_title")
		self.assertIn("&lt;June&gt;", title)  # how FMS stores it
		expected = (
			f"{title.replace('&lt;', '<').replace('&gt;', '>').replace('&amp;', '&')} (FMS expense {item})"
		)

		(offered,) = self.mine(list_expenses(company=COMPANY)["vouchers"])
		self.assertEqual(offered["marker"], f"(FMS expense {item})")
		self.assertEqual(read_day_book(offered["xml"].encode("utf-16"))["vouchers"][0]["narration"], expected)

		prepared = prepare_expense_file()
		download_expenses(prepared["batch"])
		(in_file,) = read_day_book(frappe.response["filecontent"])["vouchers"]
		self.assertEqual(in_file["narration"], expected)

		mark_batch_sent(prepared["batch"])
		frappe.get_doc("Expense Item", item).cancel()
		(reversal,) = self.mine(list_expenses(company=COMPANY)["vouchers"])
		narration = read_day_book(reversal["xml"].encode("utf-16"))["vouchers"][0]["narration"]
		self.assertIn("Fee <June> & lunch", narration)
		self.assertIn(reversal["marker"], narration)
		self.assertEqual(reversal["marker"], f"(FMS expense {item}, cancelled)")

	def test_unmapped_sub_category_uses_its_own_name(self):
		(item,) = self.expenses(75, sub=self.other_sub)
		(voucher,) = self.pending()
		self.assertEqual(voucher["tally_ledger"], self.other_sub.budget_sub_category)
		self.settings.append(
			"cost_centre_mapping", {"tally_cost_centre": "Asha 2026", "grant_agreement": self.grant.name}
		)
		self.settings.save()
		self.assertEqual(self.pending()[0]["cost_centre"], "Asha 2026")

	# ---------------------------------------------------------------- what is sent, and when

	def test_nothing_is_sent_before_a_start_date_is_set(self):
		self.expenses(100)
		self.settings.send_expenses_from = None
		self.settings.save()
		self.assertEqual(get_pending(self.settings, 1000), [])
		self.assertEqual(list_expenses(company=COMPANY)["vouchers"], [])
		self.assertIsNone(prepare_expense_file()["download"])
		self.assertEqual(get_feed_status()["waiting"], 0)

	def test_earlier_expenses_and_expenses_from_tally_are_not_sent(self):
		early, from_tally = self.expenses(100, 200)
		frappe.db.set_value("Expense Item", from_tally, "tally_guid", f"guid-{uid()}")
		self.assertEqual([v["expense_item"] for v in self.pending()], [early])
		self.settings.send_expenses_from = f"{self.year}-04-02"
		self.settings.save()
		self.assertEqual(self.pending(), [])

	def test_each_voucher_is_offered_until_tally_has_it(self):
		first, second = self.expenses(100, 200)
		offered = self.mine(list_expenses(company=COMPANY)["vouchers"])
		self.assertEqual(len(offered), 2)
		for voucher in offered:
			self.assertIn(voucher["marker"], voucher["xml"].replace("&amp;", "&"))
			self.assertIn(f"<SVCURRENTCOMPANY>{COMPANY}</SVCURRENTCOMPANY>", voucher["xml"])
			self.assertEqual(len(read_day_book(voucher["xml"].encode("utf-16"))["vouchers"]), 1)

		# Tally was closed: nothing was confirmed, so the same vouchers come again.
		again = self.mine(list_expenses(company=COMPANY)["vouchers"])
		self.assertEqual([v["key"] for v in again], [v["key"] for v in offered])

		# Tally created only the first one.
		self.assertEqual(mark_expenses_sent(json.dumps([get_key(first, "Expense")])), {"marked": 1})
		left = self.mine(list_expenses(company=COMPANY)["vouchers"])
		self.assertEqual([v["key"] for v in left], [get_key(second, "Expense")])
		# Confirming twice, or confirming something unknown, changes nothing.
		self.assertEqual(mark_expenses_sent([get_key(first, "Expense"), "no-such-voucher"]), {"marked": 0})
		self.assertEqual(frappe.db.get_value(LOG, get_key(first, "Expense"), "status"), "Sent")

	def test_only_an_offered_voucher_can_be_marked(self):
		(item,) = self.expenses(100)
		self.assertEqual(mark_expenses_sent([get_key(item, "Expense")]), {"marked": 0})
		self.assertEqual(len(self.pending()), 1)

	def test_limit_and_remaining(self):
		self.expenses(10, 20, 30)
		reply = list_expenses(company=COMPANY, limit=2)
		self.assertEqual((len(reply["vouchers"]), reply["remaining"]), (2, 1))

	def test_another_tally_company_is_refused(self):
		self.expenses(10)
		with self.assertRaisesRegex(frappe.ValidationError, "expects the Tally company"):
			list_expenses(company="Some Other Trust")

	# ---------------------------------------------------------------- cancelled and amended

	def test_cancelled_expense_is_reversed_in_tally(self):
		sent, never_sent = self.expenses(1000, 300)
		mark_expenses_sent(
			[v["key"] for v in self.mine(list_expenses(company=COMPANY)["vouchers"]) if v["amount"] == 1000]
		)
		frappe.get_doc("Expense Item", never_sent).cancel()
		self.assertEqual(self.pending(), [])

		frappe.get_doc("Expense Item", sent).cancel()
		(reversal,) = self.pending()
		self.assertEqual((reversal["entry_type"], reversal["amount"]), ("Reversal", 1000))
		self.assertIn(f"(FMS expense {sent}, cancelled)", reversal["narration"])
		content = build_vouchers_xml([reversal], COMPANY)
		self.assertEqual(
			self.lines(content),
			[(CLEARING, "", Decimal(1000)), (self.ledger, self.grant.name, Decimal(-1000))],
		)
		self.assertEqual(read_day_book(content)["vouchers"][0]["guid"], "fms-" + get_key(sent, "Reversal"))

		(voucher,) = self.send()
		self.assertEqual(voucher["kind"], "Reversal")
		self.assertEqual(self.pending(), [])

	def test_reversal_repeats_what_was_sent(self):
		(item,) = self.expenses(500)
		self.send()
		# The settings change afterwards, and the expense is cancelled and deleted.
		self.settings.clearing_ledger = "Another Clearing Ledger"
		self.settings.set("ledger_mapping", [])
		self.settings.save()
		doc = frappe.get_doc("Expense Item", item)
		doc.cancel()
		frappe.delete_doc("Expense Item", item, force=True)
		(reversal,) = self.pending()
		self.assertEqual(
			(reversal["tally_ledger"], reversal["clearing_ledger"], reversal["amount"]),
			(self.ledger, CLEARING, 500),
		)

	def test_amended_expense_is_reversed_and_sent_again(self):
		(original,) = self.expenses(100)
		self.send()
		frappe.get_doc("Expense Item", original).cancel()
		amended = amend(original, 80)
		amended.submit()
		self.items.append(amended.name)
		self.assertEqual(
			sorted((v["entry_type"], v["expense_item"], v["amount"]) for v in self.pending()),
			[("Expense", amended.name, 80), ("Reversal", original, 100)],
		)
		self.assertEqual(len(self.send()), 2)
		self.assertEqual(self.pending(), [])

	# ---------------------------------------------------------------- the file

	def test_file_is_offered_once_until_someone_answers(self):
		first, second = self.expenses(100, 200.25)
		prepared = prepare_expense_file()
		self.assertEqual(
			(prepared["download"]["expenses"], prepared["download"]["expense_amount"]), (2, 300.25)
		)
		download_expenses(prepared["batch"])
		self.assertTrue(frappe.response["filename"].endswith(".xml"))
		in_file = {v["guid"] for v in read_day_book(frappe.response["filecontent"])["vouchers"]}
		self.assertTrue({"fms-" + get_key(first, "Expense"), "fms-" + get_key(second, "Expense")} <= in_file)
		self.assertEqual(len(in_file), prepared["download"]["count"])

		# A second file would double these vouchers in Tally, so the question comes first.
		(third,) = self.expenses(50)
		again = prepare_expense_file()
		self.assertEqual(again["open_download"]["batch"], prepared["batch"])
		self.assertFalse(frappe.db.exists(LOG, get_key(third, "Expense")))
		self.assertEqual(get_feed_status()["open_download"]["count"], prepared["download"]["count"])

		# "It was not imported": everything is in the next file.
		discard_batch(prepared["batch"])
		self.assertFalse(frappe.db.exists(LOG, get_key(first, "Expense")))
		with self.assertRaisesRegex(frappe.ValidationError, "no longer available"):
			download_expenses(prepared["batch"])
		second_file = prepare_expense_file()
		self.assertEqual(second_file["download"]["count"], prepared["download"]["count"] + 1)

		# "Tally imported it."
		self.assertEqual(mark_batch_sent(second_file["batch"])["marked"], second_file["download"]["count"])
		self.assertEqual(self.pending(), [])
		self.assertIsNone(get_feed_status()["open_download"])
		self.assertIsNone(prepare_expense_file()["download"])

	# ---------------------------------------------------------------- who may do what

	def test_sent_records_are_written_only_by_the_feed(self):
		(item,) = self.expenses(100)
		with self.assertRaisesRegex(frappe.ValidationError, "writes these records itself"):
			frappe.get_doc(
				{
					"doctype": LOG,
					"voucher_key": get_key(item, "Expense"),
					"expense_item": item,
					"status": "Sent",
				}
			).insert()
		self.assertEqual(len(self.pending()), 1)

		self.send()
		doc = frappe.get_doc(LOG, get_key(item, "Expense"))
		doc.status = "Offered"
		with self.assertRaisesRegex(frappe.ValidationError, "writes these records itself"):
			doc.save()

	def test_roles(self):
		self.expenses(100)
		user = frappe.get_doc(
			{"doctype": "User", "email": f"tally-{uid().lower()}@example.com", "first_name": "Tally"}
		).insert()
		frappe.set_user(user.name)
		for call in (list_expenses, prepare_expense_file, lambda: mark_expenses_sent([])):
			with self.assertRaises(frappe.PermissionError):
				call()
		self.assertEqual(get_feed_status(), {"can_send": False})

		frappe.set_user("Administrator")
		user.add_roles("Utilisation Module View Access")
		frappe.set_user(user.name)
		status = get_feed_status()
		self.assertEqual((status["waiting"], status["can_send"]), (1, False))
		with self.assertRaises(frappe.PermissionError):
			prepare_expense_file()

		frappe.set_user("Administrator")
		user = frappe.get_doc(
			{"doctype": "User", "email": f"tally-{uid().lower()}@example.com", "first_name": "Tally"}
		).insert()
		user.add_roles("Tally Sync")
		frappe.set_user(user.name)
		vouchers = self.mine(list_expenses(company=COMPANY)["vouchers"])
		self.assertEqual(mark_expenses_sent([v["key"] for v in vouchers]), {"marked": 1})
		# The connector's user reaches expenses only through these two calls.
		self.assertFalse(frappe.has_permission("Expense Item", "read"))
		self.assertFalse(frappe.has_permission(LOG, "write"))
		self.assertFalse(frappe.has_permission(LOG, "delete"))

	# ---------------------------------------------------------------- masters and the old import

	def test_masters_hold_what_a_voucher_names(self):
		self.expenses(100)
		self.expenses(100, sub=self.other_sub)
		root = ET.fromstring(build_masters_xml())
		ledgers = {e.get("NAME"): e for e in root.iter("LEDGER")}
		for name in (self.ledger, self.other_sub.budget_sub_category):
			self.assertEqual(ledgers[name].findtext("PARENT"), "Indirect Expenses")
			self.assertEqual(ledgers[name].findtext("ISCOSTCENTRESON"), "Yes")
		self.assertEqual(ledgers[CLEARING].findtext("PARENT"), "Current Liabilities")
		self.assertEqual(ledgers[CLEARING].findtext("ISCOSTCENTRESON"), "No")
		self.assertTrue(any(e.get("NAME") == self.grant.name for e in root.iter("COSTCENTRE")))

		masters = list_masters()
		self.assertIn(self.ledger, masters["ledgers"])
		self.assertEqual(
			(masters["clearing_ledger"], masters["clearing_group"]), (CLEARING, "Current Liabilities")
		)
		reply = ET.fromstring(list_masters(reply="xml").get_data())
		kinds = {(m.findtext("KIND"), m.findtext("NAME")): m.findtext("UNDER") for m in reply.iter("MASTER")}
		self.assertEqual(kinds[("LEDGER", self.ledger)], "Indirect Expenses")
		self.assertEqual(kinds[("CLEARING", CLEARING)], "Current Liabilities")
		self.assertEqual(kinds[("GRANT", self.grant.name)], CATEGORY)

	def test_clearing_ledger_cannot_be_an_expense_ledger(self):
		self.settings.clearing_ledger = self.ledger.lower()
		with self.assertRaisesRegex(frappe.ValidationError, "clearing ledger"):
			self.settings.save()

	def test_import_from_tally_leaves_out_what_fms_sent(self):
		"""A Day Book that comes back from Tally holds the vouchers FMS put there."""
		(item,) = self.expenses(100)
		content = build_vouchers_xml(self.pending(), COMPANY)
		file = frappe.get_doc(
			{"doctype": "File", "file_name": f"{uid()}.xml", "content": content, "is_private": 1}
		).insert()
		doc = frappe.get_doc({"doctype": "Tally Import", "tally_file": file.file_url}).insert()
		self.assertEqual((len(doc.rows), doc.ready_count), (0, 0))
