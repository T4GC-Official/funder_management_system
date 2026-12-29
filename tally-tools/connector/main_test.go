package main

import (
	"context"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"path/filepath"
	"regexp"
	"strings"
	"testing"
	"time"
)

func TestPeriod(t *testing.T) {
	for now, want := range map[string]string{
		"2026-12-26": "2026-04-01 2027-03-31",
		"2027-02-01": "2026-04-01 2027-03-31",
		"2027-05-10": "2026-04-01 2028-03-31",
		"2027-07-01": "2027-04-01 2028-03-31",
	} {
		at, _ := time.Parse("2006-01-02", now)
		from, to, err := period("", at)
		if got := from.Format("2006-01-02") + " " + to.Format("2006-01-02"); err != nil || got != want {
			t.Errorf("%s: got %s (%v), want %s", now, got, err, want)
		}
	}
	if _, _, err := period("01/04/2026", time.Now()); err == nil {
		t.Error("a date in another format must be refused")
	}
}

func TestSecretNeedsHTTPS(t *testing.T) {
	for address, ok := range map[string]bool{
		"https://fms.example.org": true, "http://localhost:8000": true,
		"http://fms.example.org": false, "fms.example.org": false, "http://localhost.evil.org": false,
	} {
		if err := checkFMSURL(address); (err == nil) != ok {
			t.Errorf("%s: %v", address, err)
		}
	}
}

func TestSetupThenLoad(t *testing.T) {
	path := filepath.Join(t.TempDir(), "settings.json")
	if err := setup(path, strings.NewReader("https://fms.example.org\nkey\nsecret\n\nDemo Trust\n\n")); err != nil {
		t.Fatal(err)
	}
	c, err := loadConfig(path)
	if err != nil || c.Company != "Demo Trust" || c.TallyURL != "http://localhost:9000" || c.EveryMinutes != 30 {
		t.Fatalf("%+v %v", c, err)
	}
}

func TestOnlyMissingMastersAreSent(t *testing.T) {
	var sent string
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		raw, _ := io.ReadAll(r.Body)
		body := decodeUTF16(raw)
		switch {
		case strings.Contains(body, "<TYPE>Ledger<"):
			io.WriteString(w, `<LEDGER NAME="asha  &amp; Co">x</LEDGER>`)
		case strings.Contains(body, "Import Data"):
			sent = body
			io.WriteString(w, `<CREATED>2</CREATED>`)
		}
	}))
	defer server.Close()

	added, err := NewTally(server.URL).AddMasters(context.Background(), "Demo", Masters{
		DonorGroup: "Indirect Incomes", CostCategory: "Primary Cost Category",
		Donors: []string{"Asha & Co", "शिक्षा ₹"}, Grants: []string{"GA-1"},
	})
	if err != nil || strings.Join(added, "|") != "शिक्षा ₹|GA-1" {
		t.Fatalf("%v %v", added, err)
	}
	if strings.Contains(sent, "Asha") || !strings.Contains(sent, "शिक्षा ₹") {
		t.Error(sent)
	}
}

func TestExpenseLedgersAreAddedOnce(t *testing.T) {
	var sent string
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		raw, _ := io.ReadAll(r.Body)
		body := decodeUTF16(raw)
		switch {
		case strings.Contains(body, "<TYPE>Ledger<"):
			io.WriteString(w, `<LEDGER NAME="Travel">x</LEDGER>`)
		case strings.Contains(body, "Import Data"):
			sent = body
			io.WriteString(w, `<CREATED>2</CREATED>`)
		}
	}))
	defer server.Close()

	added, err := NewTally(server.URL).AddMasters(context.Background(), "Demo", Masters{
		CostCategory: "Primary Cost Category", ExpenseGroup: "Indirect Expenses",
		Ledgers: []string{"travel", "Rent", "RENT"}, ClearingGroup: "Current Liabilities", ClearingLedger: "FMS Expenses Payable",
	})
	if err != nil || strings.Join(added, "|") != "Rent|FMS Expenses Payable" {
		t.Fatalf("%v %v", added, err)
	}
	for _, want := range []string{
		`<NAME>Rent</NAME><PARENT>Indirect Expenses</PARENT><ISCOSTCENTRESON>Yes</ISCOSTCENTRESON>`,
		`<NAME>FMS Expenses Payable</NAME><PARENT>Current Liabilities</PARENT><ISCOSTCENTRESON>No</ISCOSTCENTRESON>`,
	} {
		if !strings.Contains(sent, want) {
			t.Errorf("missing %s in %s", want, sent)
		}
	}
}

// fakeBooks stands in for Tally and FMS together.
type fakeBooks struct {
	t          *testing.T
	narrations []string          // vouchers Tally holds
	refuse     map[string]string // marker: what Tally answers instead of creating
	offered    []Expense         // what FMS wants in Tally
	sendFrom   string
	created    []string // import requests Tally accepted
	marked     []string // keys FMS was told about
	periods    []string
	failMark   bool
	forgetful  bool // Tally stores vouchers, but does not list their narrations
}

func (b *fakeBooks) tally(w http.ResponseWriter, r *http.Request) {
	raw, _ := io.ReadAll(r.Body)
	body := decodeUTF16(raw)
	switch {
	case strings.Contains(body, "<TYPE>Company<"):
		io.WriteString(w, `<ENVELOPE><COMPANY NAME="Demo Trust"><GUID>209741c4-f2f0-49e8-8cf1-e3fe6cc273aa</GUID></COMPANY></ENVELOPE>`)
	case strings.Contains(body, "<TYPE>Voucher<"):
		b.periods = append(b.periods, body[strings.Index(body, "<SVFROMDATE"):strings.Index(body, "</SVTODATE>")])
		var list strings.Builder
		for _, narration := range b.narrations {
			list.WriteString(`<VOUCHER REMOTEID="x"><NARRATION TYPE="String">` + escape(narration) + `</NARRATION></VOUCHER>`)
		}
		io.WriteString(w, "<ENVELOPE>"+list.String()+"</ENVELOPE>")
	case strings.Contains(body, "<REPORTNAME>Vouchers<"):
		for marker, answer := range b.refuse {
			if strings.Contains(body, escape(marker)) {
				io.WriteString(w, answer)
				return
			}
		}
		b.created = append(b.created, body)
		if m := regexp.MustCompile(`(?s)<NARRATION>(.*?)</NARRATION>`).FindStringSubmatch(body); m != nil && !b.forgetful {
			b.narrations = append(b.narrations, unescape(m[1]))
		}
		io.WriteString(w, `<ENVELOPE><CREATED>1</CREATED><ALTERED>0</ALTERED><ERRORS>0</ERRORS></ENVELOPE>`)
	case strings.Contains(body, "Import Data"):
		io.WriteString(w, `<ENVELOPE><CREATED>0</CREATED></ENVELOPE>`)
	default:
		io.WriteString(w, `<ENVELOPE></ENVELOPE>`)
	}
}

func (b *fakeBooks) fms(w http.ResponseWriter, r *http.Request) {
	if r.Header.Get("Authorization") != "token key:secret" {
		w.WriteHeader(http.StatusForbidden)
		return
	}
	reply := func(message any) { json.NewEncoder(w).Encode(map[string]any{"message": message}) }
	switch {
	case strings.HasSuffix(r.URL.Path, "masters.list_masters"):
		reply(Masters{Company: "Demo Trust", CostCategory: "Primary Cost Category"})
	case strings.HasSuffix(r.URL.Path, "expenses.list_expenses"):
		if r.Method != http.MethodPost || r.FormValue("company") != "Demo Trust" {
			b.t.Errorf("list_expenses: %s %q", r.Method, r.FormValue("company"))
		}
		reply(Expenses{SendFrom: b.sendFrom, Vouchers: b.offered})
	case strings.HasSuffix(r.URL.Path, "expenses.mark_expenses_sent"):
		if b.failMark {
			w.WriteHeader(http.StatusBadGateway)
			return
		}
		var keys []string
		if err := json.Unmarshal([]byte(r.FormValue("keys")), &keys); err != nil {
			b.t.Error(err)
		}
		b.marked = append(b.marked, keys...)
		// Like FMS: what is marked is not offered again.
		var left []Expense
		for _, voucher := range b.offered {
			if !contains(keys, voucher.Key) {
				left = append(left, voucher)
			}
		}
		b.offered = left
		reply(map[string]int{"marked": len(keys)})
	default:
		w.WriteHeader(http.StatusNotFound)
	}
}

func contains(list []string, item string) bool {
	for _, each := range list {
		if each == item {
			return true
		}
	}
	return false
}

func expense(n int, date string) Expense {
	marker := fmt.Sprintf("(FMS expense EI-Bus & taxi ₹-%04d)", n)
	return Expense{
		Key: fmt.Sprintf("key-%d", n), Kind: "Expense", Date: date, Amount: 100, Marker: marker,
		XML: `<ENVELOPE><HEADER><TALLYREQUEST>Import Data</TALLYREQUEST></HEADER><BODY><IMPORTDATA><REQUESTDESC><REPORTNAME>Vouchers</REPORTNAME></REQUESTDESC>` +
			`<REQUESTDATA><TALLYMESSAGE><VOUCHER VCHTYPE="Journal" ACTION="Create"><NARRATION>Bus &amp; taxi ₹ ` + escape(marker) + `</NARRATION></VOUCHER></TALLYMESSAGE></REQUESTDATA></IMPORTDATA></BODY></ENVELOPE>`,
	}
}

func runExpenses(t *testing.T, b *fakeBooks) error {
	b.t = t
	if b.sendFrom == "" {
		b.sendFrom = "2026-04-01"
	}
	tally := httptest.NewServer(http.HandlerFunc(b.tally))
	defer tally.Close()
	fms := httptest.NewServer(http.HandlerFunc(b.fms))
	defer fms.Close()
	c := Config{FMSURL: fms.URL, APIKey: "key", APISecret: "secret", TallyURL: tally.URL}
	return once(context.Background(), "expenses", c, NewTally(c.TallyURL), NewFMS(c))
}

func TestExpensesAreCreatedAndReported(t *testing.T) {
	b := &fakeBooks{offered: []Expense{expense(1, "2026-07-02"), expense(2, "2026-05-10")}}
	if err := runExpenses(t, b); err != nil {
		t.Fatal(err)
	}
	if len(b.created) != 2 || strings.Join(b.marked, "|") != "key-1|key-2" {
		t.Fatalf("created %d, marked %v", len(b.created), b.marked)
	}
	// Hindi and the rupee sign must reach Tally intact.
	if !strings.Contains(b.created[0], "Bus &amp; taxi ₹ (FMS expense EI-Bus &amp; taxi ₹-0001)") {
		t.Error(b.created[0])
	}
	// Tally is asked before the vouchers are created, and once more afterwards.
	if len(b.periods) != 2 || !strings.Contains(b.periods[0], ">20260510<") || !strings.Contains(b.periods[0], ">20260702") {
		t.Error(b.periods)
	}
}

func TestStopsWhenItCannotFindItsOwnVouchers(t *testing.T) {
	// A Tally that does not return narrations would let the same voucher be created twice.
	b := &fakeBooks{offered: []Expense{expense(1, "2026-07-02")}, forgetful: true}
	err := runExpenses(t, b)
	if err == nil || !strings.Contains(err.Error(), "cannot find") {
		t.Fatalf("%v", err)
	}
	// Tally confirmed the voucher, so FMS knows about it and does not offer it again.
	if len(b.created) != 1 || strings.Join(b.marked, "|") != "key-1" {
		t.Fatalf("created %d, marked %v", len(b.created), b.marked)
	}
}

func TestTallyAnswers(t *testing.T) {
	for answer, held := range map[string]bool{
		`<RESPONSE><CREATED>1</CREATED><ALTERED>0</ALTERED><ERRORS>0</ERRORS></RESPONSE>`: true,
		// Tally recognised a voucher it was sent before.
		`<RESPONSE><CREATED>0</CREATED><ALTERED>1</ALTERED><ERRORS>0</ERRORS></RESPONSE>`: true,
		`<RESPONSE><CREATED>1</CREATED></RESPONSE>`:                                       true,
		`<RESPONSE><CREATED>0</CREATED><ALTERED>0</ALTERED><ERRORS>0</ERRORS></RESPONSE>`: false,
		`<RESPONSE><CREATED>0</CREATED><ALTERED>1</ALTERED><ERRORS>1</ERRORS></RESPONSE>`: false,
		`<RESPONSE><CREATED>2</CREATED><ERRORS>0</ERRORS></RESPONSE>`:                     false,
		`<html>Bad gateway</html>`: false,
	} {
		server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) { io.WriteString(w, answer) }))
		err := NewTally(server.URL).CreateVoucher(context.Background(), "<ENVELOPE/>")
		server.Close()
		if (err == nil) != held {
			t.Errorf("%s: %v", answer, err)
		}
	}
}

func TestVoucherThatTallyHoldsIsNotCreatedAgain(t *testing.T) {
	// The last run created the voucher, but FMS could not be told.
	b := &fakeBooks{
		offered:    []Expense{expense(1, "2026-07-02"), expense(2, "2026-07-03")},
		narrations: []string{"Rent for June", "Bus & taxi ₹ (FMS expense EI-Bus & taxi ₹-0001)"},
	}
	if err := runExpenses(t, b); err != nil {
		t.Fatal(err)
	}
	if len(b.created) != 1 || !strings.Contains(b.created[0], "-0002)") {
		t.Fatalf("created: %v", b.created)
	}
	if strings.Join(b.marked, "|") != "key-1|key-2" {
		t.Fatalf("marked: %v", b.marked)
	}
}

func TestRefusedVoucherIsNotReported(t *testing.T) {
	second := expense(2, "2026-07-03")
	third := expense(3, "2026-07-04")
	b := &fakeBooks{
		offered: []Expense{expense(1, "2026-07-02"), second, third},
		refuse: map[string]string{
			second.Marker: `<ENVELOPE><LINEERROR>Ledger 'Travel' does not exist!</LINEERROR><CREATED>0</CREATED><ERRORS>1</ERRORS></ENVELOPE>`,
			third.Marker:  `<ENVELOPE><CREATED>0</CREATED><ERRORS>0</ERRORS></ENVELOPE>`,
		},
	}
	err := runExpenses(t, b)
	if err == nil || !strings.Contains(err.Error(), "2 voucher(s) were not added") {
		t.Fatalf("%v", err)
	}
	if len(b.created) != 1 || strings.Join(b.marked, "|") != "key-1" {
		t.Fatalf("created %d, marked %v", len(b.created), b.marked)
	}
}

func TestRunAgainWhenFMSCouldNotBeTold(t *testing.T) {
	b := &fakeBooks{offered: []Expense{expense(1, "2026-07-02")}, failMark: true}
	if err := runExpenses(t, b); err == nil || !strings.Contains(err.Error(), "Run this again") {
		t.Fatalf("%v", err)
	}
	if len(b.created) != 1 || len(b.marked) != 0 {
		t.Fatalf("created %d, marked %v", len(b.created), b.marked)
	}
}

func TestNothingIsSentBeforeFMSHasAStartDate(t *testing.T) {
	b := &fakeBooks{offered: []Expense{expense(1, "2026-07-02")}, sendFrom: "none"}
	b.sendFrom = ""
	b.t = t
	tally := httptest.NewServer(http.HandlerFunc(b.tally))
	defer tally.Close()
	fms := httptest.NewServer(http.HandlerFunc(b.fms))
	defer fms.Close()
	c := Config{FMSURL: fms.URL, APIKey: "key", APISecret: "secret", TallyURL: tally.URL}
	if err := once(context.Background(), "expenses", c, NewTally(c.TallyURL), NewFMS(c)); err != nil {
		t.Fatal(err)
	}
	if len(b.created) != 0 || len(b.marked) != 0 {
		t.Fatalf("created %d, marked %v", len(b.created), b.marked)
	}
}
