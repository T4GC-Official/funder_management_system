package main

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"mime/multipart"
	"net/http"
	"net/url"
	"regexp"
	"strings"
	"time"
)

type Masters struct {
	Company      string   `json:"company"`
	DonorGroup   string   `json:"donor_group"`
	CostCategory string   `json:"cost_category"`
	Donors       []string `json:"donors"`
	Grants       []string `json:"grants"`
}

type SyncResult struct {
	Name    string `json:"name"`
	URL     string `json:"url"`
	Message string `json:"message"`
}

type FMS struct {
	URL, Key, Secret string
	client           *http.Client
}

func NewFMS(c Config) *FMS {
	return &FMS{URL: strings.TrimRight(c.FMSURL, "/"), Key: c.APIKey, Secret: c.APISecret, client: &http.Client{Timeout: 5 * time.Minute}}
}

func (f *FMS) call(ctx context.Context, method, path, contentType string, body io.Reader, out any) error {
	req, err := http.NewRequestWithContext(ctx, method, f.URL+"/api/method/funder_management_system.tally."+path, body)
	if err != nil {
		return err
	}
	req.Header.Set("Authorization", "token "+f.Key+":"+f.Secret)
	req.Header.Set("Accept", "application/json")
	if contentType != "" {
		req.Header.Set("Content-Type", contentType)
	}
	res, err := f.client.Do(req)
	if err != nil {
		return fmt.Errorf("FMS could not be reached: %w", err)
	}
	defer res.Body.Close()
	data, err := io.ReadAll(res.Body)
	if err != nil {
		return fmt.Errorf("reading the answer from FMS: %w", err)
	}
	if res.StatusCode != http.StatusOK {
		return fmt.Errorf("FMS refused the request (%d): %s", res.StatusCode, serverMessage(res.StatusCode, data))
	}
	if err := json.Unmarshal(data, &struct {
		Message any `json:"message"`
	}{out}); err != nil {
		return errors.New("this address did not answer like FMS. Check fms_url")
	}
	return nil
}

var tags = regexp.MustCompile(`<[^>]*>`)

// serverMessage finds the text FMS would show on screen.
func serverMessage(status int, data []byte) string {
	var reply struct {
		Messages string `json:"_server_messages"`
	}
	var list []string
	if json.Unmarshal(data, &reply) == nil && json.Unmarshal([]byte(reply.Messages), &list) == nil {
		for _, item := range list {
			var m struct {
				Message string `json:"message"`
			}
			if json.Unmarshal([]byte(item), &m) == nil && m.Message != "" {
				return tags.ReplaceAllString(m.Message, "")
			}
		}
	}
	switch status {
	case http.StatusUnauthorized, http.StatusForbidden:
		return "check the API key and secret, and that the user has the role Tally Sync"
	case http.StatusNotFound:
		return "the Tally feature is not installed on this FMS site"
	case http.StatusRequestEntityTooLarge:
		return "too many vouchers at once. Set a later from_date"
	}
	return "see the Error Log in FMS"
}

func (f *FMS) Masters(ctx context.Context) (m Masters, err error) {
	err = f.call(ctx, http.MethodGet, "masters.list_masters", "", nil, &m)
	return m, err
}

func (f *FMS) SendVouchers(ctx context.Context, c Company, from, to time.Time, vouchers string) (r SyncResult, err error) {
	var body bytes.Buffer
	form := multipart.NewWriter(&body)
	part, err := form.CreateFormFile("file", "vouchers.xml")
	if err != nil {
		return r, err
	}
	if _, err = io.WriteString(part, vouchers); err != nil {
		return r, err
	}
	for key, value := range map[string]string{
		"from_date": from.Format("2006-01-02"), "to_date": to.Format("2006-01-02"),
		"company": c.Name, "company_id": c.ID, "source": "connector",
	} {
		if err = form.WriteField(key, value); err != nil {
			return r, err
		}
	}
	if err = form.Close(); err != nil {
		return r, err
	}
	err = f.call(ctx, http.MethodPost, "sync.receive_vouchers", form.FormDataContentType(), &body, &r)
	return r, err
}

func checkFMSURL(raw string) error {
	u, err := url.Parse(raw)
	if err != nil || u.Host == "" {
		return errors.New("fms_url must look like https://fms.example.org")
	}
	local := u.Hostname() == "localhost" || u.Hostname() == "127.0.0.1"
	if u.Scheme != "https" && !(u.Scheme == "http" && local) {
		return errors.New("fms_url must start with https://, so that the API secret and your accounts are encrypted")
	}
	return nil
}
