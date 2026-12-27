package main

import (
	"context"
	"io"
	"net/http"
	"net/http/httptest"
	"path/filepath"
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
