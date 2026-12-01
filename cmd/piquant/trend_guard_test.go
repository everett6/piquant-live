package main

import (
	"context"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"sync/atomic"
	"testing"
	"time"

	"piquant-live/internal/collect"
	"piquant-live/internal/trend"
)

func TestSpotPriceReadsTheTicker(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/products/BTC-USD/ticker" {
			_, _ = w.Write([]byte(`{"price":"91234.5"}`))
			return
		}
		http.Error(w, "no", http.StatusNotFound)
	}))
	defer srv.Close()
	old := collect.CoinbaseCandlesBase
	collect.CoinbaseCandlesBase = srv.URL
	defer func() { collect.CoinbaseCandlesBase = old }()
	p, err := spotPrice(context.Background(), srv.Client(), "BTC-USD")
	if err != nil || p != 91234.5 {
		t.Fatalf("got %v %v", p, err)
	}
	if _, err := spotPrice(context.Background(), srv.Client(), "ETH-USD"); err == nil {
		t.Fatal("want an error for HTTP 404")
	}
}

func TestEmergencyPassSavesOnlyWhenALedgerStops(t *testing.T) {
	path := filepath.Join(t.TempDir(), "trend_state.json")
	st := trend.NewState("2026-01-01")
	for name, l := range st.Ledgers {
		if name != "P1_btc_eth_2x" {
			delete(st.Ledgers, name)
			continue
		}
		l.Pos, l.PosAlt = 2, 2
		l.Days = []trend.DayRec{{Date: "2026-11-18", Equity: 1, CloseB: 100, CloseE: 10}}
	}
	if err := st.Save(path); err != nil {
		t.Fatal(err)
	}
	if f, err := emergencyPass(path, 95, 9.5, 0, time.Now()); err != nil || len(f) != 0 {
		t.Fatalf("fired at -10%%: %v %v", f, err)
	}
	if f, err := emergencyPass(path, 80, 8, 0, time.Now()); err != nil || len(f) != 1 {
		t.Fatalf("want one stop at -40%%, got %v %v", f, err)
	}
	back, err := trend.Load(path)
	if err != nil || back.Ledgers["P1_btc_eth_2x"].Pos != 0 || back.Ledgers["P1_btc_eth_2x"].EmergencyStops != 1 {
		t.Fatalf("not saved: %v", err)
	}
}

// A damaged file (and backup) must be reported and left alone, not replaced by a new ledger.
func TestDamagedTrendFileIsReportedAndKept(t *testing.T) {
	var calls atomic.Int64
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		calls.Add(1)
		_, _ = w.Write([]byte("[]"))
	}))
	defer srv.Close()
	old := collect.CoinbaseCandlesBase
	collect.CoinbaseCandlesBase = srv.URL
	defer func() { collect.CoinbaseCandlesBase = old }()

	dir := t.TempDir()
	path := filepath.Join(dir, "trend_state.json")
	for _, p := range []string{path, path + ".bak"} {
		if err := os.WriteFile(p, []byte(`{"ledgers":`), 0o644); err != nil {
			t.Fatal(err)
		}
	}
	if _, err := emergencyPass(path, 80, 8, 0, time.Now()); err == nil {
		t.Fatal("want an error for a damaged file")
	}
	ctx, cancel := context.WithTimeout(context.Background(), 300*time.Millisecond)
	defer cancel()
	runTrendCore(ctx, dir, nil)
	b, err := os.ReadFile(path)
	if err != nil || string(b) != `{"ledgers":` || calls.Load() != 0 {
		t.Fatalf("damaged file touched: %q err=%v fetches=%d", b, err, calls.Load())
	}
}
