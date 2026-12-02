package main

import (
	"bytes"
	"encoding/json"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"piquant-live/internal/trend"
)

func TestRegimeCommand(t *testing.T) {
	dir := t.TempDir()
	if err := runRegimeCommand([]string{"--dir", dir}, &bytes.Buffer{}); err == nil {
		t.Fatal("missing state must be an error")
	}
	var h []trend.Day
	t0 := time.Date(2026, 1, 1, 0, 0, 0, 0, time.UTC)
	for i := 0; i < 60; i++ {
		h = append(h, trend.Day{Date: t0.AddDate(0, 0, i).Format("2006-01-02"), Close: 100 + float64(i)})
	}
	st := trend.NewState(h[59].Date)
	st.Seed(h)
	if err := st.Save(filepath.Join(dir, "trend_state.json")); err != nil {
		t.Fatal(err)
	}

	var buf bytes.Buffer
	if err := runRegimeCommand([]string{"--dir", dir, "--json"}, &buf); err != nil {
		t.Fatal(err)
	}
	var out struct {
		Note  string                       `json:"note"`
		Coins map[string]trend.MarketFacts `json:"coins"`
	}
	if err := json.Unmarshal(buf.Bytes(), &out); err != nil {
		t.Fatalf("--json must print valid JSON: %v\n%s", err, buf.String())
	}
	if b := out.Coins["BTC"]; b.Close != 159 || b.Date != h[59].Date || out.Note != trend.RegimeNote {
		t.Fatalf("unexpected output: %+v", out)
	}
	if _, ok := out.Coins["ETH"]; ok {
		t.Fatal("coin without history must be left out")
	}

	buf.Reset()
	if err := runRegimeCommand([]string{"--dir", dir}, &buf); err != nil {
		t.Fatal(err)
	}
	if s := buf.String(); !strings.Contains(s, "BTC "+h[59].Date) || !strings.Contains(s, "vs SMA200 n/a") ||
		!strings.Contains(s, "20% rule: no label yet") {
		t.Fatalf("unexpected text output:\n%s", s)
	}
}
