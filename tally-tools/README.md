# Tally tools

Two ways to send Tally vouchers to FMS without exporting a file. Both fill a **Tally Import** in FMS that a person reviews. Neither creates expenses by itself. Use one of them, or both.

| | Connector | Add-on |
|---|---|---|
| What it is | A small Windows program | A "Sync with FMS" menu inside Tally |
| When it runs | On a schedule, or by double-click | When someone chooses it in Tally |
| Period | This financial year (April to June: also the year before) | The period set in Tally with Alt+F2 |

Tested with TallyPrime 7.2.1.

## 1. In FMS, once

1. Create a user, for example `tally@your-org.org`, with only the role **Tally Sync**. This role can add drafts, but cannot import expenses.
2. On that user, under *API Access*, choose *Generate Keys*. Keep the API key and secret private.

## 2. Connector

1. In Tally, press F1 > Settings > Connectivity and let TallyPrime act as *Both* or *Server* on port 9000.
2. Put `fms-tally-connector.exe` in its own folder on the computer where Tally runs, and double-click it. The first time it asks for the FMS address and keys. After that a double-click sends the vouchers.
3. To run it by itself, add it to the Windows Task Scheduler with the argument `sync`, for example every hour. Tally must be open with the company loaded.

Commands: `setup`, `check`, `masters` (adds new donors and grants to Tally), `sync`, `watch`.

The keys are stored in `fms-tally-connector.json` next to the program. Keep that folder private.

Build it with `CGO_ENABLED=0 GOOS=windows GOARCH=amd64 go build -trimpath -ldflags "-s -w"`.

## 3. Add-on

1. Open `fms-sync.tdl` in Notepad, fill in the three settings at the top, and save it on the Tally computer.
2. In Tally, press F1 > TDLs & Add-Ons > F4 (Manage Local TDLs). Set *Load selected TDL files on startup* to Yes and enter the full path of the file.
3. Gateway of Tally now has **Sync with FMS**.

## Notes

- Existing ledgers and cost centres in Tally are never changed. Only missing ones are added.
- Vouchers deleted in Tally are noticed, because the whole period is sent each time.
