// Connector between TallyPrime and FMS. It runs on the computer where Tally is open.
package main

import (
	"bufio"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log"
	"os"
	"os/signal"
	"path/filepath"
	"strings"
	"time"
)

const usage = `FMS Tally Connector

  setup     ask for the FMS address and keys, and save them
  check     test the connection to Tally and FMS, and change nothing
  masters   add new FMS donors and grants to Tally
  sync      send Tally vouchers to FMS for review
  watch     run sync again and again, every "every_minutes"

Without a command it runs setup the first time, and sync after that.`

type Config struct {
	FMSURL       string `json:"fms_url"`
	APIKey       string `json:"api_key"`
	APISecret    string `json:"api_secret"`
	TallyURL     string `json:"tally_url"`
	Company      string `json:"tally_company"`
	FromDate     string `json:"from_date"`
	EveryMinutes int    `json:"every_minutes"`
}

func main() {
	command, doubleClicked := "sync", len(os.Args) < 2
	path := configPath()
	if !doubleClicked {
		command = strings.ToLower(os.Args[1])
	} else if _, err := os.Stat(path); errors.Is(err, os.ErrNotExist) {
		command = "setup"
	}

	if file, err := os.OpenFile(filepath.Join(filepath.Dir(path), "fms-tally-connector.log"), os.O_CREATE|os.O_APPEND|os.O_WRONLY, 0o600); err == nil {
		defer file.Close()
		log.SetOutput(io.MultiWriter(os.Stdout, file))
	} else {
		log.SetOutput(os.Stdout)
	}

	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt)
	defer stop()
	err := run(ctx, command, path)
	if err != nil {
		log.Println("ERROR:", err)
	}
	if doubleClicked {
		fmt.Print("\nPress Enter to close this window.")
		_, _ = bufio.NewReader(os.Stdin).ReadString('\n')
	}
	if err != nil {
		os.Exit(1)
	}
}

func run(ctx context.Context, command, path string) error {
	switch command {
	case "setup":
		if err := setup(path, os.Stdin); err != nil {
			return err
		}
		return run(ctx, "check", path)
	case "check", "masters", "sync", "watch":
	default:
		fmt.Println(usage)
		return nil
	}

	c, err := loadConfig(path)
	if err != nil {
		return err
	}
	tally, fms := NewTally(c.TallyURL), NewFMS(c)
	if command != "watch" {
		return once(ctx, command, c, tally, fms)
	}

	for {
		// Tally may be closed at times. The next round simply tries again.
		if err := once(ctx, "sync", c, tally, fms); err != nil {
			log.Println("ERROR:", err)
		}
		select {
		case <-ctx.Done():
			return nil
		case <-time.After(time.Duration(c.EveryMinutes) * time.Minute):
		}
	}
}

func once(ctx context.Context, command string, c Config, tally *Tally, fms *FMS) error {
	companies, err := tally.Companies(ctx)
	if err != nil {
		return err
	}
	company, err := chooseCompany(companies, c.Company)
	if err != nil {
		return err
	}

	switch command {
	case "check", "masters":
		masters, err := fms.Masters(ctx)
		if err != nil {
			return err
		}
		if command == "check" {
			log.Printf("Tally is connected: %s", company.Name)
			log.Printf("FMS is connected: %d donor(s), %d grant(s)", len(masters.Donors), len(masters.Grants))
			return nil
		}
		if masters.Company != "" && normalise(masters.Company) != normalise(company.Name) {
			return fmt.Errorf("FMS expects the Tally company %q, but %q is open", masters.Company, company.Name)
		}
		added, err := tally.AddMasters(ctx, company.Name, masters)
		if err != nil {
			return err
		}
		if len(added) == 0 {
			log.Println("Tally already has every FMS donor and grant.")
			return nil
		}
		log.Printf("Added to Tally: %s", strings.Join(added, ", "))
		return nil
	}

	from, to, err := period(c.FromDate, time.Now())
	if err != nil {
		return err
	}
	vouchers, count, err := tally.Vouchers(ctx, company.Name, from, to)
	if err != nil {
		return err
	}
	result, err := fms.SendVouchers(ctx, company, from, to, vouchers)
	if err != nil {
		return err
	}
	log.Printf("Read %d voucher(s) from %s, %s to %s.", count, company.Name, from.Format("2 Jan 2006"), to.Format("2 Jan 2006"))
	log.Println(result.Message)
	if result.URL != "" {
		log.Println(result.URL)
	}
	return nil
}

func chooseCompany(open []Company, wanted string) (Company, error) {
	names := make([]string, len(open))
	for i, company := range open {
		names[i] = company.Name
		if wanted != "" && normalise(company.Name) == normalise(wanted) {
			return company, nil
		}
	}
	if wanted != "" {
		return Company{}, fmt.Errorf("the company %q is not open in Tally. Open now: %s", wanted, strings.Join(names, ", "))
	}
	if len(open) > 1 {
		return Company{}, fmt.Errorf("several companies are open in Tally. Write one of them as tally_company in the settings file: %s", strings.Join(names, ", "))
	}
	return open[0], nil
}

// period runs to the end of this financial year (April to March). Until June it also covers the
// year before, because its last entries are often made late.
func period(fromDate string, now time.Time) (from, to time.Time, err error) {
	year := now.Year()
	if now.Month() < time.April {
		year--
	}
	to = time.Date(year+1, time.March, 31, 0, 0, 0, 0, time.UTC)
	if fromDate != "" {
		if from, err = time.Parse("2006-01-02", fromDate); err != nil {
			return from, to, errors.New("from_date must be written like 2026-04-01")
		}
		if from.After(to) {
			return from, to, errors.New("from_date is after the end of this financial year")
		}
		return from, to, nil
	}
	if now.Month() >= time.April && now.Month() <= time.June {
		year--
	}
	return time.Date(year, time.April, 1, 0, 0, 0, 0, time.UTC), to, nil
}

func configPath() string {
	exe, err := os.Executable()
	if err != nil {
		return "fms-tally-connector.json"
	}
	return filepath.Join(filepath.Dir(exe), "fms-tally-connector.json")
}

func loadConfig(path string) (Config, error) {
	c := Config{}
	data, err := os.ReadFile(path)
	if errors.Is(err, os.ErrNotExist) {
		return c, errors.New(`no settings yet. Run "setup" first`)
	} else if err != nil {
		return c, err
	}
	// Notepad may add a byte order mark at the start of the file.
	if err := json.Unmarshal([]byte(strings.TrimPrefix(string(data), "\ufeff")), &c); err != nil {
		return c, fmt.Errorf("%s is not valid: %w", path, err)
	}
	if c.TallyURL == "" {
		c.TallyURL = "http://localhost:9000"
	}
	if c.EveryMinutes < 5 {
		c.EveryMinutes = 30
	}
	if c.APIKey == "" || c.APISecret == "" {
		return c, errors.New("api_key and api_secret are missing in the settings file")
	}
	return c, checkFMSURL(c.FMSURL)
}

func setup(path string, input io.Reader) error {
	in := bufio.NewReader(input)
	ask := func(question, preset string) string {
		if preset != "" {
			question += " [" + preset + "]"
		}
		fmt.Print(question + ": ")
		answer, _ := in.ReadString('\n')
		if answer = strings.TrimSpace(answer); answer == "" {
			return preset
		}
		return answer
	}
	c := Config{EveryMinutes: 30}
	fmt.Println("In FMS, create a user with only the role Tally Sync, and choose Generate Keys under its API Access.")
	c.FMSURL = ask("FMS address, like https://fms.example.org", "")
	if err := checkFMSURL(c.FMSURL); err != nil {
		return err
	}
	c.APIKey = ask("API key", "")
	c.APISecret = ask("API secret", "")
	c.TallyURL = ask("Tally address", "http://localhost:9000")
	c.Company = ask("Company name in Tally (empty if only one is open)", "")
	c.FromDate = ask("Send vouchers from (YYYY-MM-DD, empty for this financial year)", "")

	data, err := json.MarshalIndent(c, "", "  ")
	if err != nil {
		return err
	}
	if err := os.WriteFile(path, data, 0o600); err != nil {
		return fmt.Errorf("saving the settings: %w", err)
	}
	fmt.Println("Saved in", path)
	return nil
}
