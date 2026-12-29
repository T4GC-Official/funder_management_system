# Copyright (c) 2026, Tech4Good Community and contributors
# For license information, please see license.txt

import gzip
import xml.etree.ElementTree as ET
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import frappe
from frappe.utils import add_to_date, flt

from funder_management_system.tally.day_book import DayBookError, read_day_book, voucher_lines
from funder_management_system.tally.masters import build_masters_xml, list_masters
from funder_management_system.tally.sync import receive_vouchers
from funder_management_system.tests.compat import IntegrationTestCase, UnitTestCase
from funder_management_system.tests.tally_sample import COMPANY, day_book, voucher
from funder_management_system.tests.test_logic_fixes import (
	make_budget_plan,
	make_category,
	make_donor,
	make_fy,
	make_grant,
	random_fy_start_year,
	uid,
)
from funder_management_system.utilisation_module.doctype.tally_import import tally_import
from funder_management_system.utilisation_module.doctype.tally_import.tally_import import (
	check_import,
	fill_rows,
	import_in_background,
	start_import,
	upload_day_book,
)

EXTRA_TEST_RECORD_DEPENDENCIES = []
IGNORE_TEST_RECORD_DEPENDENCIES = []


def read_lines(content, category="Primary Cost Category"):
	return [
		(line["ledger"], line["cost_centre"], line["debit"])
		for v in read_day_book(content)["vouchers"]
		for line in voucher_lines(v, category)
	]


class TestDayBook(UnitTestCase):
	def test_reads_all_encodings(self):
		entries = [("Travel & Stay", 500, [("GA ₹", 500)]), ("Bank", -500)]
		for encoding in ("utf-8", "utf-8-sig", "utf-16", "utf-16-le"):
			book = read_day_book(day_book(voucher("g-1", "2026-05-10", entries), encoding=encoding))
			self.assertEqual(book["company"], COMPANY)
			self.assertEqual(str(book["vouchers"][0]["date"]), "2026-05-10")
			self.assertEqual(
				[(x["ledger"], x["cost_centre"], x["debit"]) for x in voucher_lines(book["vouchers"][0])],
				[("Travel & Stay", "GA ₹", Decimal(500)), ("Bank", "", Decimal(-500))],
			)

	def test_split_and_partly_allocated_ledger(self):
		content = day_book(
			voucher("g-1", "2026-05-10", [("Travel", 1000, [("A", 600), ("B", 300)]), ("Bank", -1000)])
		)
		self.assertEqual(
			read_lines(content)[:3],
			[("Travel", "A", Decimal(600)), ("Travel", "B", Decimal(300)), ("Travel", "", Decimal(100))],
		)

	def test_parallel_cost_categories_are_not_counted_twice(self):
		content = day_book(
			voucher(
				"g-1",
				"2026-05-10",
				[("Travel", 1000, [("A", 1000), ("Pune", 1000, "City")]), ("Bank", -1000)],
			)
		)
		self.assertEqual(read_lines(content)[0], ("Travel", "A", Decimal(1000)))
		self.assertEqual(len(read_lines(content)), 2)

	def test_foreign_currency_and_invoice_vouchers(self):
		content = b"""<ENVELOPE><VOUCHER VCHTYPE="Purchase" REMOTEID="g-9"><DATE>20260510</DATE>
			<LEDGERENTRIES.LIST><LEDGERNAME>Vendor</LEDGERNAME><AMOUNT>8300.00</AMOUNT></LEDGERENTRIES.LIST>
			<ALLINVENTORYENTRIES.LIST><STOCKITEMNAME>Pens</STOCKITEMNAME><ACCOUNTINGALLOCATIONS.LIST>
			<LEDGERNAME>Stationery</LEDGERNAME><AMOUNT>-$100.00 @ Rs. 83/$ = -Rs. 8,300.00</AMOUNT>
			</ACCOUNTINGALLOCATIONS.LIST></ALLINVENTORYENTRIES.LIST></VOUCHER></ENVELOPE>"""
		self.assertEqual(
			read_lines(content), [("Vendor", "", Decimal(-8300)), ("Stationery", "", Decimal(8300))]
		)

	def test_unusable_files_are_refused(self):
		for content in (
			b"not xml",
			b"<ENVELOPE><DSPVCHDATE>1-Apr-26</DSPVCHDATE></ENVELOPE>",
			b'<!DOCTYPE a [<!ENTITY x "y">]><ENVELOPE>&x;</ENVELOPE>',
			b"<ENVELOPE><VOUCHER><DATE>20260510</DATE></VOUCHER></ENVELOPE>",
		):
			with self.assertRaises(DayBookError):
				read_day_book(content)

	def test_real_tallyprime_export(self):
		path = Path(__file__).parent / "data" / "tallyprime-7.2.1-daybook.xml.gz"
		with gzip.open(path) as f:
			content = f.read()
		self.assertEqual(read_day_book(content)["company"], "Demo Trust")
		self.assertEqual([v["optional"] for v in read_day_book(content)["vouchers"]], [False] * 5 + [True])
		self.assertEqual(
			[line for line in read_lines(content) if line[0] == "Office Rent"],
			[
				("Office Rent", "GA-2026-0001-Asha Foundation", Decimal(18000)),
				("Office Rent", "GA-2026-0002-Bright & Co. CSR", Decimal(12000)),
			],
		)


class TestTallyImport(IntegrationTestCase):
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
		self.guid = f"guid-{uid()}"
		self.travel, self.rent = f"Travel {uid()}", f"Rent {uid()}"
		settings = frappe.get_single("Tally Settings")
		settings.update({"tally_company": COMPANY, "cost_category": "Primary Cost Category"})
		settings.set("ledger_mapping", [])
		settings.set("cost_centre_mapping", [])
		settings.append("ledger_mapping", {"tally_ledger": self.travel, "budget_sub_category": self.sub.name})
		settings.append(
			"ledger_mapping", {"tally_ledger": self.rent, "budget_sub_category": self.other_sub.name}
		)
		settings.save()

	def tearDown(self):
		frappe.set_user("Administrator")

	def day(self, value="05-10"):
		return f"{self.year}-{value}"

	def payment(self, amount=1000, ledger=None, centre=None, date=None, guid=None, extra=""):
		centre = self.grant.name if centre is None else centre
		return voucher(
			guid or self.guid,
			date or self.day(),
			[
				(ledger or self.travel, amount, [(centre, amount)] if centre else []),
				("HDFC Bank", -amount),
			],
			number="PMT/7",
			extra=extra,
		)

	def upload(self, *vouchers, **kwargs):
		file = frappe.get_doc(
			{
				"doctype": "File",
				"file_name": f"{uid()}.xml",
				"content": day_book(*vouchers, **kwargs),
				"is_private": 1,
			}
		).insert()
		return frappe.get_doc({"doctype": "Tally Import", "tally_file": file.file_url}).insert()

	def run_import(self, doc):
		start_import(doc.name)
		doc.reload()
		return doc

	def spent(self):
		return flt(
			frappe.get_doc("Grant Agreement", self.grant.name).tranche_table[0].total_tranche_expenditure
		)

	def unskip(self, doc):
		for row in doc.rows:
			row.skip_row = 0
		doc.save()

	def test_ready_voucher_becomes_a_submitted_expense(self):
		doc = self.upload(self.payment())
		self.assertEqual([row.status for row in doc.rows], ["Ready"], doc.rows[0].message)
		self.assertEqual(doc.left_out_ledgers, "")
		self.run_import(doc)

		self.assertEqual(doc.status, "Imported")
		item = frappe.get_doc("Expense Item", doc.rows[0].expense_item)
		self.assertEqual(item.docstatus, 1)
		self.assertEqual(
			(item.donor, item.grant_agreement, item.grant_agreement_tranche, item.sub_category),
			(self.grant.donor, self.grant.name, "Tranche-1", self.sub.name),
		)
		self.assertEqual(
			(item.budget_plan, item.financial_year, item.quarters, item.utilised_amount),
			(self.plan.name, self.fy, "Q1", 1000),
		)
		self.assertEqual((item.tally_voucher_number, str(item.expense_date)), ("PMT/7", self.day()))
		self.assertEqual(self.spent(), 1000)
		record = frappe.get_doc("Utilisation Record", item.urn)
		self.assertEqual(record.grand_total, 1000)
		self.assertEqual(record.utilisation_child_table[0].utilisation_status, "Submitted")

	def test_same_file_twice_adds_nothing(self):
		self.run_import(self.upload(self.payment()))
		again = self.upload(self.payment())
		self.assertEqual((len(again.rows), again.already_imported_count), (0, 1))
		self.assertEqual(self.spent(), 1000)

	def test_two_open_imports_of_one_voucher(self):
		first, second = self.upload(self.payment()), self.upload(self.payment())
		self.run_import(first)
		with self.assertRaisesRegex(frappe.ValidationError, "already imported"):
			start_import(second.name)
		self.assertEqual(self.spent(), 1000)

	def test_changed_amount_replaces_the_expense(self):
		first = self.run_import(self.upload(self.payment(1000)))
		doc = self.upload(self.payment(1500))
		self.assertEqual(
			[(row.change_type, row.status) for row in doc.rows], [("Changed in Tally", "Skipped")]
		)
		self.assertEqual(self.spent(), 1000)

		self.unskip(doc)
		self.run_import(doc)
		self.assertEqual(frappe.db.get_value("Expense Item", first.rows[0].expense_item, "docstatus"), 2)
		self.assertEqual(self.spent(), 1500)
		self.assertEqual(self.upload(self.payment(1500)).already_imported_count, 1)

	def test_changed_ledger_goes_in_together_or_not_at_all(self):
		self.run_import(self.upload(self.payment()))
		doc = self.upload(self.payment(ledger=self.rent))
		self.assertEqual({row.change_type for row in doc.rows}, {"Changed in Tally", "Removed in Tally"})
		self.assertEqual({row.status for row in doc.rows}, {"Skipped"})

		doc.rows[1].skip_row = 0
		doc.save()
		with self.assertRaisesRegex(frappe.ValidationError, "changed in Tally"):
			start_import(doc.name)

		doc.reload()
		self.unskip(doc)
		self.run_import(doc)
		self.assertEqual(self.spent(), 1000)
		self.assertEqual(
			frappe.get_all(
				"Expense Item", filters={"tally_guid": self.guid, "docstatus": 1}, pluck="sub_category"
			),
			[self.other_sub.name],
		)

	def test_voucher_cancelled_in_tally(self):
		self.run_import(self.upload(self.payment()))
		doc = self.upload(self.payment(extra="<ISCANCELLED>Yes</ISCANCELLED>"))
		self.assertEqual([row.change_type for row in doc.rows], ["Removed in Tally"])
		self.unskip(doc)
		self.run_import(doc)
		self.assertEqual((self.spent(), doc.status), (0, "Imported"))

	def test_expense_cancelled_in_fms_is_not_brought_back_silently(self):
		first = self.run_import(self.upload(self.payment()))
		frappe.get_doc("Expense Item", first.rows[0].expense_item).cancel()
		doc = self.upload(self.payment())
		self.assertEqual([(r.change_type, r.status) for r in doc.rows], [("Cancelled in FMS", "Skipped")])

	def test_amount_amended_in_fms_is_not_seen_as_a_tally_change(self):
		first = self.run_import(self.upload(self.payment()))
		item = frappe.get_doc("Expense Item", first.rows[0].expense_item)
		item.cancel()
		amended = frappe.copy_doc(item)
		amended.update({"amended_from": item.name, "docstatus": 0, "utilised_amount": 900})
		amended.insert()
		amended.submit()
		again = self.upload(self.payment())
		self.assertEqual((len(again.rows), again.already_imported_count), (0, 1))

	def test_optional_vouchers_and_unmapped_ledgers_are_reported(self):
		doc = self.upload(
			self.payment(extra="<ISOPTIONAL>Yes</ISOPTIONAL>"),
			self.payment(ledger="Vendor Payable", centre="", guid=f"guid-{uid()}"),
			self.payment(ledger="New Ledger", guid=f"guid-{uid()}"),
			self.payment(centre="", guid=f"guid-{uid()}"),
		)
		self.assertEqual(doc.optional_count, 1)
		self.assertIn("Vendor Payable: 1 line(s)", doc.left_out_ledgers)
		self.assertEqual([row.status for row in doc.rows], ["Review"] * 2)
		self.assertIn("sub-category", doc.rows[0].message)
		self.assertIn("grant agreement", doc.rows[1].message)

	def test_credit_to_an_expense_ledger_is_never_imported(self):
		doc = self.upload(self.payment(-200))
		self.assertEqual([(r.change_type, r.status) for r in doc.rows], [("Reversal", "Skipped")])
		self.unskip(doc)
		self.assertEqual(doc.rows[0].status, "Review")

	def test_fill_rows_and_remember(self):
		ledger, centre = f"Conveyance {uid()}", f"Project {uid()}"
		doc = self.upload(
			self.payment(ledger=ledger, centre=centre),
			self.payment(ledger=ledger, centre=centre, guid=f"guid-{uid()}"),
		)
		self.assertEqual(doc.review_count, 2)
		values = {"budget_sub_category": self.sub.name, "grant_agreement": self.grant.name}
		fill_rows(doc.name, [doc.rows[0].name], values, remember=1)
		doc.reload()
		self.assertEqual(doc.ready_count, 2)
		self.assertEqual(
			self.upload(self.payment(ledger=ledger.upper(), centre=centre, guid="x-1")).ready_count, 1
		)

	def test_grant_with_several_tranches_asks_for_one(self):
		grant = make_grant(make_donor(), self.year, total=100000)
		doc = self.upload(self.payment(centre=grant.name))
		self.assertIn("Choose a tranche", doc.rows[0].message)
		fill_rows(doc.name, [doc.rows[0].name], {"tranche": "Tranche-2"})
		self.run_import(doc)
		self.assertEqual(
			[
				t.total_tranche_expenditure
				for t in frappe.get_doc("Grant Agreement", grant.name).tranche_table
			],
			[0, 1000],
		)

	def test_uploader_accepts_only_a_day_book(self):
		self.addCleanup(setattr, frappe.local, "request", getattr(frappe.local, "request", None))
		frappe.local.request = frappe._dict(method="POST", host="test_site", headers={})
		frappe.db.set_single_value("System Settings", "allowed_file_extensions", "PDF")
		frappe.local.uploaded_filename = "DayBook.xml"

		frappe.local.uploaded_file = b"<html><script>alert(1)</script></html>"
		with self.assertRaises(frappe.ValidationError):
			upload_day_book()

		frappe.local.uploaded_file = day_book(self.payment())
		file = upload_day_book()
		self.assertTrue(file.is_private and file.file_url.endswith(".xml.gz"))
		doc = frappe.get_doc({"doctype": "Tally Import", "tally_file": file.file_url}).insert()
		self.assertEqual(doc.ready_count, 1)

	# ---------------------------------------------------------------- connector and add-on

	company_id = "209741c4-f2f0-49e8-8cf1-e3fe6cc273aa"

	def sync(self, *vouchers, from_day="04-01", to_day="12-31", **kwargs):
		self.addCleanup(setattr, frappe.local, "request", getattr(frappe.local, "request", None))
		frappe.local.request = frappe._dict(
			method="POST", host="test_site", headers={}, files={}, get_data=lambda: day_book(*vouchers)
		)
		return receive_vouchers(self.day(from_day), self.day(to_day), self.company_id, COMPANY, **kwargs)

	def test_sync_fills_one_draft_and_keeps_what_people_chose(self):
		grant = make_grant(make_donor(), self.year, total=100000)
		guid = f"{self.company_id}-{uid()}"
		result = self.sync(self.payment(centre=grant.name, guid=guid))
		self.assertEqual((result["ready"], result["to_review"]), (0, 1))
		doc = frappe.get_doc("Tally Import", result["name"])
		self.assertEqual((doc.source, doc.status), ("Tally Connector", "Draft"))
		self.assertFalse(frappe.db.exists("Expense Item", {"tally_guid": guid}))

		fill_rows(doc.name, [doc.rows[0].name], {"tranche": "Tranche-2"})
		self.assertIn("No changes", self.sync(self.payment(centre=grant.name, guid=guid))["message"])
		again = self.sync(
			self.payment(centre=grant.name, guid=guid), self.payment(guid=f"{self.company_id}-{uid()}")
		)
		self.assertEqual((again["name"], again["ready"]), (doc.name, 2))
		doc.reload()
		self.assertEqual(doc.rows[0].tranche, "Tranche-2")
		self.assertEqual(
			frappe.db.count("File", {"attached_to_name": doc.name, "attached_to_doctype": "Tally Import"}), 1
		)

	def test_sync_notices_a_deleted_voucher(self):
		first, second = (f"{self.company_id}-{uid()}" for _ in range(2))
		result = self.sync(self.payment(guid=first), self.payment(500, guid=second))
		self.run_import(frappe.get_doc("Tally Import", result["name"]))
		self.assertEqual(self.spent(), 1500)
		self.assertIn(
			"up to date", self.sync(self.payment(guid=first), self.payment(500, guid=second))["message"]
		)

		# A shorter period, or another company, says nothing about a voucher it does not cover.
		self.sync(self.payment(guid=first), to_day="05-10")
		self.assertIsNone(
			self.sync(self.payment(guid=second, date=self.day("08-01")), from_day="09-01")["name"]
		)

		result = self.sync(self.payment(guid=first))
		doc = frappe.get_doc("Tally Import", result["name"])
		self.assertEqual([(r.change_type, r.status) for r in doc.rows], [("Not in Tally", "Skipped")])
		self.assertEqual(self.spent(), 1500)
		self.unskip(doc)
		self.run_import(doc)
		self.assertEqual(self.spent(), 1000)

	def test_skipped_line_is_not_offered_again(self):
		kept, skipped = (f"{self.company_id}-{uid()}" for _ in range(2))
		doc = frappe.get_doc(
			"Tally Import", self.sync(self.payment(guid=kept), self.payment(guid=skipped))["name"]
		)
		next(row for row in doc.rows if row.tally_guid == skipped).skip_row = 1
		doc.save()
		self.run_import(doc)
		self.assertIn("up to date", self.sync(self.payment(guid=kept), self.payment(guid=skipped))["message"])

	def test_empty_answer_from_tally_cancels_nothing(self):
		result = self.sync(self.payment(guid=f"{self.company_id}-{uid()}"))
		self.run_import(frappe.get_doc("Tally Import", result["name"]))
		self.assertIsNone(self.sync()["name"])

	def test_sync_role_can_send_but_not_import(self):
		user = frappe.get_doc(
			{
				"doctype": "User",
				"email": f"{uid().lower()}@example.com",
				"first_name": "Tally",
				"send_welcome_email": 0,
			}
		)
		user.insert(ignore_permissions=True)
		frappe.set_user(user.name)
		with self.assertRaises(frappe.PermissionError):
			self.sync(self.payment())
		with patch.object(frappe.db, "rollback"):
			reply = self.sync(self.payment(), reply="xml").get_data(as_text=True)
		self.assertIn("<STATUS>0</STATUS>", reply)

		frappe.set_user("Administrator")
		user.add_roles("Tally Sync")
		frappe.set_user(user.name)
		self.assertIn(self.grant.name, list_masters()["grants"])
		reply = self.sync(self.payment(guid=f"{self.company_id}-{uid()}"), source="addon", reply="xml")
		self.assertIn("<STATUS>1</STATUS>", reply.get_data(as_text=True))
		name = frappe.get_last_doc("Tally Import").name
		with self.assertRaises(frappe.PermissionError):
			start_import(name)

	def test_wrong_company_is_refused(self):
		with self.assertRaisesRegex(frappe.ValidationError, "Another Trust"):
			self.upload(self.payment(), company="Another Trust")

	def test_failure_leaves_nothing_behind(self):
		doc = self.upload(self.payment())
		frappe.db.savepoint("before_import")
		with patch.object(
			tally_import, "create_utilisation_entries", return_value={"status": False, "message": "boom"}
		):
			with self.assertRaisesRegex(frappe.ValidationError, "boom"):
				start_import(doc.name)
		frappe.db.rollback(save_point="before_import")
		doc.reload()
		self.assertEqual((self.spent(), doc.status), (0, "Draft"))

	def test_many_rows_are_split_and_run_in_the_background(self):
		doc = self.upload(*[self.payment(10, guid=f"guid-{uid()}") for _ in range(30)])
		with patch.object(frappe, "enqueue") as enqueue:
			self.assertTrue(start_import(doc.name)["background"])
		self.assertEqual(enqueue.call_args.kwargs["name"], doc.name)
		with self.assertRaisesRegex(frappe.ValidationError, "still running"):
			start_import(doc.name)
		with patch.object(frappe.db, "commit"):
			import_in_background(doc.name)
		doc.reload()
		self.assertEqual((doc.status, doc.imported_count, self.spent()), ("Imported", 30, 300))
		self.assertEqual(len({row.utilisation_record for row in doc.rows}), 2)

	def test_imported_expense_can_be_deleted(self):
		doc = self.run_import(self.upload(self.payment()))
		item = frappe.get_doc("Expense Item", doc.rows[0].expense_item)
		item.cancel()
		frappe.delete_doc("Expense Item", item.name)
		self.assertFalse(frappe.db.exists("Expense Item", item.name))

	def test_permissions(self):
		doc = self.upload(self.payment())
		users = {}
		for role in ("Utilisation Module Full Access", "Utilisation Module View Access"):
			user = frappe.get_doc(
				{
					"doctype": "User",
					"email": f"{uid().lower()}@example.com",
					"first_name": "T",
					"send_welcome_email": 0,
				}
			)
			user.flags.no_welcome_mail = True
			user.insert(ignore_permissions=True)
			user.add_roles(role)
			users[role] = user.name

		frappe.set_user(users["Utilisation Module View Access"])
		with self.assertRaises(frappe.PermissionError):
			start_import(doc.name)
		frappe.set_user(users["Utilisation Module Full Access"])
		self.run_import(doc)
		self.assertEqual(doc.status, "Imported")

	# ---------------------------------------------------------------- what a save may change

	def test_saving_cannot_change_what_tally_sent(self):
		other = self.run_import(self.upload(self.payment(guid=f"guid-{uid()}"))).rows[0].expense_item
		doc = self.upload(self.payment())
		doc.rows[0].update(
			{
				"amount": 999999,
				"change_type": "Not in Tally",
				"previous_expense_item": other,
				"status": "Imported",
			}
		)
		doc.status = "Imported"
		doc.save()
		row = doc.rows[0]
		self.assertEqual((row.amount, row.change_type, row.previous_expense_item), (1000, "New", None))
		self.assertEqual((row.status, doc.status), ("Ready", "Draft"))

		doc.append("rows", {"change_type": "Not in Tally", "previous_expense_item": other, "amount": 1})
		with self.assertRaisesRegex(frappe.ValidationError, "cannot be added or removed"):
			doc.save()
		self.assertEqual(frappe.db.get_value("Expense Item", other, "docstatus"), 1)

	def test_new_import_cannot_bring_its_own_rows(self):
		doc = self.upload(self.payment())
		copy = frappe.get_doc(
			{
				"doctype": "Tally Import",
				"tally_file": doc.tally_file,
				"rows": [{"change_type": "New", "amount": 5, "status": "Imported"}],
			}
		)
		with self.assertRaisesRegex(frappe.ValidationError, "cannot be added or removed"):
			copy.insert()

	def test_only_the_expense_of_a_tally_line_is_replaced(self):
		other = self.run_import(self.upload(self.payment(guid=f"guid-{uid()}"))).rows[0].expense_item
		self.run_import(self.upload(self.payment()))
		doc = self.upload(self.payment(1500))
		# Written straight into the database, past every check a save makes.
		frappe.db.set_value(
			"Tally Import Row",
			doc.rows[0].name,
			{
				"previous_expense_item": other,
				"skip_row": 0,
				"status": "Ready",
				"change_type": "Not in Tally",
				"line_key": "planted",
			},
		)
		frappe.db.set_value("Tally Import", doc.name, "ready_count", 1)
		with self.assertRaisesRegex(frappe.ValidationError, "did not come from this Tally line"):
			start_import(doc.name)
		self.assertEqual(frappe.db.get_value("Expense Item", other, "docstatus"), 1)

	def test_lost_import_is_freed(self):
		doc = self.upload(*[self.payment(10, guid=f"guid-{uid()}") for _ in range(30)])
		with patch.object(frappe, "enqueue"):
			start_import(doc.name)
		with self.assertRaisesRegex(frappe.ValidationError, "still running"):
			check_import(doc.name)

		# The worker was stopped: the job is gone and nothing was written.
		frappe.db.set_value("Tally Import", doc.name, "import_started_on", add_to_date(None, minutes=-10))
		with patch.object(tally_import, "is_job_enqueued", return_value=False):
			self.assertEqual(check_import(doc.name), "Failed")
		doc.reload()
		self.assertIn("stopped before it finished", doc.error_message)
		self.assertEqual(self.spent(), 0)
		with patch.object(frappe, "enqueue") as enqueue:
			self.assertTrue(start_import(doc.name)["background"])
		self.assertEqual(enqueue.call_args.kwargs["job_id"], f"tally_import::{doc.name}")

		# A job that is still queued or running is left alone.
		frappe.db.set_value("Tally Import", doc.name, "import_started_on", add_to_date(None, minutes=-10))
		with patch.object(tally_import, "is_job_enqueued", return_value=True):
			with self.assertRaisesRegex(frappe.ValidationError, "still running"):
				check_import(doc.name)

	def test_sync_is_not_blocked_by_a_lost_import(self):
		guids = [f"{self.company_id}-{uid()}" for _ in range(30)]
		vouchers = [self.payment(10, guid=guid) for guid in guids]
		name = self.sync(*vouchers)["name"]
		with patch.object(frappe, "enqueue"):
			start_import(name)
		with self.assertRaisesRegex(frappe.ValidationError, "being imported now"):
			self.sync(*vouchers, self.payment(guid=f"{self.company_id}-{uid()}"))
		frappe.db.set_value("Tally Import", name, "import_started_on", add_to_date(None, hours=-3))
		result = self.sync(*vouchers, self.payment(guid=f"{self.company_id}-{uid()}"))
		self.assertEqual((result["name"], result["ready"]), (name, 31))

	def test_copy_of_an_expense_has_no_tally_reference(self):
		doc = self.run_import(self.upload(self.payment()))
		item = frappe.get_doc("Expense Item", doc.rows[0].expense_item)
		copy = frappe.copy_doc(item, ignore_no_copy=False)
		self.assertEqual((copy.tally_guid, copy.tally_line_key, copy.tally_amount), (None, None, None))
		self.assertEqual(copy.utilised_amount, 1000)

	def test_only_a_tally_envelope_is_read(self):
		with self.assertRaisesRegex(DayBookError, "ENVELOPE"):
			read_day_book(b"<html><body>Bad gateway</body></html>", allow_empty=True)

	def test_masters_file(self):
		root = ET.fromstring(build_masters_xml())
		centre = next(e for e in root.iter("COSTCENTRE") if e.get("NAME") == self.grant.name)
		self.assertEqual(centre.findtext("CATEGORY"), "Primary Cost Category")
		ledger = next(e for e in root.iter("LEDGER") if e.get("NAME") == self.grant.donor)
		self.assertEqual(ledger.findtext("PARENT"), "Indirect Incomes")
