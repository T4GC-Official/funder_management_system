package main

import (
	"bytes"
	"context"
	"encoding/binary"
	"encoding/xml"
	"errors"
	"fmt"
	"io"
	"net/http"
	"regexp"
	"strings"
	"time"
	"unicode/utf16"
)

// Tally answers slowly for large periods, and not at all while a dialog is open in it.
const tallyTimeout = 5 * time.Minute

type Company struct {
	Name string
	ID   string
}

type Tally struct {
	URL    string
	client *http.Client
}

func NewTally(url string) *Tally {
	// Tally runs on this computer or this office network, so a web proxy must not be used.
	return &Tally{URL: url, client: &http.Client{Transport: &http.Transport{Proxy: nil}, Timeout: tallyTimeout}}
}

// send exchanges UTF-16 text, the only encoding in which Tally keeps Hindi names and ₹ intact.
func (t *Tally) send(ctx context.Context, body string) (string, error) {
	units := utf16.Encode([]rune(body))
	data := make([]byte, 0, len(units)*2)
	for _, u := range units {
		data = binary.LittleEndian.AppendUint16(data, u)
	}
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, t.URL, bytes.NewReader(data))
	if err != nil {
		return "", err
	}
	req.Header.Set("Content-Type", "text/xml;charset=utf-16")
	res, err := t.client.Do(req)
	if err != nil {
		return "", fmt.Errorf("Tally did not answer at %s. Open Tally with your company and close any open dialog (%w)", t.URL, err)
	}
	defer res.Body.Close()
	raw, err := io.ReadAll(res.Body)
	if err != nil {
		return "", fmt.Errorf("reading Tally's answer: %w", err)
	}
	answer := decodeUTF16(raw)
	if m := regexp.MustCompile(`(?s)<LINEERROR>(.*?)</LINEERROR>`).FindStringSubmatch(answer); m != nil {
		return "", errors.New("Tally reported: " + unescape(m[1]))
	}
	return answer, nil
}

func decodeUTF16(raw []byte) string {
	if len(raw) < 2 || (raw[1] != 0 && !(raw[0] == 0xff && raw[1] == 0xfe)) {
		return string(raw)
	}
	units := make([]uint16, 0, len(raw)/2)
	for i := 0; i+1 < len(raw); i += 2 {
		units = append(units, binary.LittleEndian.Uint16(raw[i:]))
	}
	return strings.TrimPrefix(string(utf16.Decode(units)), "\ufeff")
}

func collection(kind, company, period, fetch string) string {
	selected := ""
	if company != "" {
		selected = "<SVCURRENTCOMPANY>" + escape(company) + "</SVCURRENTCOMPANY>"
	}
	return `<ENVELOPE><HEADER><VERSION>1</VERSION><TALLYREQUEST>Export</TALLYREQUEST><TYPE>Collection</TYPE><ID>FMSCollection</ID></HEADER>` +
		`<BODY><DESC><STATICVARIABLES><SVEXPORTFORMAT>$$SysName:XML</SVEXPORTFORMAT>` + selected + period + `</STATICVARIABLES>` +
		`<TDL><TDLMESSAGE><COLLECTION NAME="FMSCollection"><TYPE>` + kind + `</TYPE>` + fetch + `</COLLECTION></TDLMESSAGE></TDL></DESC></BODY></ENVELOPE>`
}

func (t *Tally) Companies(ctx context.Context) ([]Company, error) {
	answer, err := t.send(ctx, collection("Company", "", "", "<FETCH>Name,GUID</FETCH>"))
	if err != nil {
		return nil, err
	}
	var found []Company
	for _, m := range regexp.MustCompile(`(?s)<COMPANY NAME="([^"]*)".*?<GUID[^>]*>([^<]*)</GUID>`).FindAllStringSubmatch(answer, -1) {
		found = append(found, Company{Name: unescape(m[1]), ID: strings.TrimSpace(m[2])})
	}
	if len(found) == 0 {
		return nil, errors.New("no company is open in Tally")
	}
	return found, nil
}

// Vouchers returns every voucher of the period with only the fields that FMS needs.
func (t *Tally) Vouchers(ctx context.Context, company string, from, to time.Time) (string, int, error) {
	period := fmt.Sprintf(`<SVFROMDATE TYPE="Date">%s</SVFROMDATE><SVTODATE TYPE="Date">%s</SVTODATE>`, from.Format("20060102"), to.Format("20060102"))
	const lines = "AllLedgerEntries."
	fetch := `<FETCH>Date,GUID,VoucherTypeName,VoucherNumber,PartyLedgerName,Narration,IsCancelled,IsOptional</FETCH><FETCH>` +
		strings.Join([]string{
			lines + "LedgerName", lines + "Amount",
			lines + "CategoryAllocations.Category",
			lines + "CategoryAllocations.CostCentreAllocations.Name",
			lines + "CategoryAllocations.CostCentreAllocations.Amount",
		}, ",") + `</FETCH>`
	answer, err := t.send(ctx, collection("Voucher", company, period, fetch))
	if err != nil {
		return "", 0, err
	}
	if !strings.Contains(answer, "</ENVELOPE>") {
		return "", 0, errors.New("Tally's answer was cut off")
	}
	return answer, strings.Count(answer, "<VOUCHER REMOTEID="), nil
}

// Narrations returns the narration of every voucher of the period. FMS writes the ID of the
// expense into the narration, which shows whether Tally already holds a voucher.
func (t *Tally) Narrations(ctx context.Context, company string, from, to time.Time) ([]string, error) {
	period := fmt.Sprintf(`<SVFROMDATE TYPE="Date">%s</SVFROMDATE><SVTODATE TYPE="Date">%s</SVTODATE>`, from.Format("20060102"), to.Format("20060102"))
	answer, err := t.send(ctx, collection("Voucher", company, period, "<FETCH>Date,Narration</FETCH>"))
	if err != nil {
		return nil, err
	}
	if !strings.Contains(answer, "</ENVELOPE>") {
		return nil, errors.New("Tally's answer was cut off")
	}
	var found []string
	for _, m := range regexp.MustCompile(`(?s)<NARRATION[^>]*>(.*?)</NARRATION>`).FindAllStringSubmatch(answer, -1) {
		found = append(found, unescape(m[1]))
	}
	return found, nil
}

// CreateVoucher sends one import request and succeeds only when Tally reports that it now
// holds the voucher: one created, or one altered when Tally recognised a voucher it was
// sent before.
func (t *Tally) CreateVoucher(ctx context.Context, request string) error {
	answer, err := t.send(ctx, request)
	if err != nil {
		return err
	}
	count := func(tag string) string {
		if m := regexp.MustCompile(`<` + tag + `>\s*(\d+)\s*</` + tag + `>`).FindStringSubmatch(answer); m != nil {
			return m[1]
		}
		return "0"
	}
	if count("ERRORS") != "0" {
		return errors.New("Tally reported an error for the voucher")
	}
	if created, altered := count("CREATED"), count("ALTERED"); (created == "1" && altered == "0") || (created == "0" && altered == "1") {
		return nil
	}
	return errors.New("Tally did not confirm the voucher")
}

func (t *Tally) names(ctx context.Context, company, kind string) (map[string]bool, error) {
	answer, err := t.send(ctx, collection(kind, company, "", "<FETCH>Name</FETCH>"))
	if err != nil {
		return nil, err
	}
	tag := strings.ToUpper(strings.ReplaceAll(kind, " ", ""))
	found := map[string]bool{}
	for _, m := range regexp.MustCompile(`<`+tag+` NAME="([^"]*)"`).FindAllStringSubmatch(answer, -1) {
		found[normalise(unescape(m[1]))] = true
	}
	return found, nil
}

// AddMasters creates the ledgers and cost centres that Tally does not have. Existing ones are
// never sent, because Tally would move a ledger back to the group named here.
func (t *Tally) AddMasters(ctx context.Context, company string, m Masters) (added []string, err error) {
	ledgers, err := t.names(ctx, company, "Ledger")
	if err != nil {
		return nil, err
	}
	centres, err := t.names(ctx, company, "Cost Centre")
	if err != nil {
		return nil, err
	}
	categories, err := t.names(ctx, company, "Cost Category")
	if err != nil {
		return nil, err
	}

	var body strings.Builder
	add := func(tag, name, rest string) {
		fmt.Fprintf(&body, `<TALLYMESSAGE><%s NAME="%s" ACTION="Create"><NAME>%s</NAME>%s</%s></TALLYMESSAGE>`, tag, escape(name), escape(name), rest, tag)
		added = append(added, name)
	}
	if !categories[normalise(m.CostCategory)] && normalise(m.CostCategory) != "primary cost category" {
		add("COSTCATEGORY", m.CostCategory, "<ALLOCATEREVENUE>Yes</ALLOCATEREVENUE>")
	}
	for _, donor := range m.Donors {
		if !ledgers[normalise(donor)] {
			add("LEDGER", donor, "<PARENT>"+escape(m.DonorGroup)+"</PARENT><ISCOSTCENTRESON>Yes</ISCOSTCENTRESON>")
		}
	}
	for _, grant := range m.Grants {
		if !centres[normalise(grant)] {
			add("COSTCENTRE", grant, "<CATEGORY>"+escape(m.CostCategory)+"</CATEGORY>")
		}
	}
	for _, ledger := range m.Ledgers {
		if !ledgers[normalise(ledger)] {
			ledgers[normalise(ledger)] = true
			add("LEDGER", ledger, "<PARENT>"+escape(m.ExpenseGroup)+"</PARENT><ISCOSTCENTRESON>Yes</ISCOSTCENTRESON>")
		}
	}
	if m.ClearingLedger != "" && !ledgers[normalise(m.ClearingLedger)] {
		add("LEDGER", m.ClearingLedger, "<PARENT>"+escape(m.ClearingGroup)+"</PARENT><ISCOSTCENTRESON>No</ISCOSTCENTRESON>")
	}
	if len(added) == 0 {
		return nil, nil
	}

	answer, err := t.send(ctx, `<ENVELOPE><HEADER><TALLYREQUEST>Import Data</TALLYREQUEST></HEADER><BODY><IMPORTDATA><REQUESTDESC>`+
		`<REPORTNAME>All Masters</REPORTNAME><STATICVARIABLES><SVCURRENTCOMPANY>`+escape(company)+`</SVCURRENTCOMPANY></STATICVARIABLES>`+
		`</REQUESTDESC><REQUESTDATA>`+body.String()+`</REQUESTDATA></IMPORTDATA></BODY></ENVELOPE>`)
	if err != nil {
		return nil, err
	}
	created := regexp.MustCompile(`<CREATED>(\d+)</CREATED>`).FindStringSubmatch(answer)
	if created == nil || created[1] != fmt.Sprint(len(added)) {
		return nil, fmt.Errorf("Tally did not create all of these: %s", strings.Join(added, ", "))
	}
	return added, nil
}

func normalise(name string) string { return strings.ToLower(strings.Join(strings.Fields(name), " ")) }

func escape(s string) string {
	var b bytes.Buffer
	_ = xml.EscapeText(&b, []byte(s))
	return b.String()
}

func unescape(s string) string {
	var v struct {
		Text string `xml:",chardata"`
	}
	if xml.Unmarshal([]byte("<a>"+s+"</a>"), &v) != nil {
		return s
	}
	return v.Text
}
