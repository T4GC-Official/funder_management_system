# Tally tools

Two helpers for the Tally computer. Both bring FMS data into TallyPrime. Neither changes or deletes anything that exists in Tally.

| | Connector | Add-on |
|---|---|---|
| What it is | A small Windows program | A "Sync with FMS" menu inside Tally |
| What it adds to Tally | Donors, grants, expense ledgers and expense vouchers | Donors, grants and expense ledgers |
| When it runs | On a schedule, or by double-click | When someone chooses it in Tally |

The add-on does not add expense vouchers. For those, use the connector, or the file from *Download Expenses for Tally* in Tally Settings in FMS.

Neither tool has been run against TallyPrime in this version. The connector was checked against a stand-in for Tally. The add-on's file was changed and not run at all. Try both on a copy of your company first.

## 1. In FMS, once

1. Create a user, for example `tally@your-org.org`, with only the role **Tally Sync**. This role can fetch expense vouchers and mark them as sent. It cannot open or change expenses.
2. On that user, under *API Access*, choose *Generate Keys*. Keep the API key and secret private.
3. In **Tally Settings**, fill in *Send Expenses Dated From*. Nothing is sent while it is empty.

## 2. Connector

1. In Tally, press F1 > Settings > Connectivity and let TallyPrime act as *Both* or *Server* on port 9000.
2. Put `fms-tally-connector.exe` in its own folder on the computer where Tally runs, and double-click it. The first time it asks for the FMS address and keys. After that a double-click adds the new expenses to Tally.
3. To run it by itself, add it to the Windows Task Scheduler with the argument `expenses`, for example every hour. Tally must be open with the company loaded.

What `expenses` does, in this order:

1. It creates the ledgers and cost centres that Tally does not have.
2. It asks FMS for the vouchers that are not marked as sent.
3. It reads the narrations of Tally's vouchers for those dates. Each FMS voucher carries the ID of its expense in the narration, like `(FMS expense EI-Bus tickets-0001)`. A voucher that Tally already holds is not created again.
4. It creates the others one by one, and tells FMS about each voucher that Tally confirmed. A voucher that Tally refused is tried again the next time.

Do not remove the text in brackets from a narration in Tally. It is how a voucher is recognised. After adding vouchers, the connector reads the narrations once more. If it cannot find its own vouchers, it stops with a message and sends nothing further.

Commands: `setup`, `check`, `expenses`, `masters` (only the ledgers and cost centres), `watch` (repeats `expenses`), and `sync` (the other direction: sends Tally vouchers to FMS for review).

The keys are stored in `fms-tally-connector.json` next to the program. Keep that folder private.

Build it with `CGO_ENABLED=0 GOOS=windows GOARCH=amd64 go build -trimpath -ldflags "-s -w"`.

## 3. Add-on

1. Open `fms-sync.tdl` in Notepad, fill in the three settings at the top, and save it on the Tally computer.
2. In Tally, press F1 > TDLs & Add-Ons > F4 (Manage Local TDLs). Set *Load selected TDL files on startup* to Yes and enter the full path of the file.
3. Gateway of Tally now has **Sync with FMS** > *Get Donors, Grants and Ledgers*.

If you used an earlier `fms-sync.tdl`, replace it when FMS is updated. The earlier file would create the new expense ledgers as cost centres.

## Notes

- Existing ledgers and cost centres in Tally are never changed. Only missing ones are added.
- An expense cancelled in FMS after it was sent arrives as a second Journal that reverses the first.
- New expense ledgers are created with cost centres switched on, and the clearing ledger without. On an expense ledger that already exists, check that *Cost centres are applicable* is Yes, or Tally may store a voucher without its grant.
