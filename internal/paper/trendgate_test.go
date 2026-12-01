package paper

import (
	"strings"
	"testing"
	"time"

	"piquant-live/internal/engine"
)

func TestTrendGateStates(t *testing.T) {
	now := time.Date(2026, 11, 12, 1, 0, 0, 0, time.UTC)
	g := NewTrendGate(48 * time.Hour)
	if g.AllowLongEntry(now) || g.Snapshot(now).Regime != "UNKNOWN" {
		t.Fatal("unknown regime must block long entries")
	}
	g.Set(true, 75000, 70000, now)
	if !g.AllowLongEntry(now) || g.AllowShortEntry(now) || g.Snapshot(now).Regime != "UP" {
		t.Fatal("UP must allow longs only")
	}
	if g.AllowLongEntry(now.Add(49*time.Hour)) || g.Snapshot(now.Add(49*time.Hour)).Regime != "UNKNOWN" {
		t.Fatal("stale regime must block")
	}
	g.Set(false, 65000, 70000, now)
	if g.AllowLongEntry(now) || g.Snapshot(now).Regime != "DOWN" {
		t.Fatal("DOWN must block longs")
	}
}

func TestEngineTrendEntryAllowed(t *testing.T) {
	cfg := testDryRunConfig(t.TempDir())
	cfg.Symbols = []string{"BTCUSDT"}
	e, err := NewDryRunEngine(cfg, engine.NewSPSCRing(16), nil)
	if err != nil {
		t.Fatal(err)
	}
	now := time.Now()
	if !e.trendEntryAllowed("BUY", now) || !e.trendEntryAllowed("SELL", now) {
		t.Fatal("no gate: both sides allowed")
	}
	g := NewTrendGate(48 * time.Hour)
	e.SetTrendGate(g)
	if e.trendEntryAllowed("BUY", now) || e.trendEntryAllowed("SELL", now) {
		t.Fatal("unknown regime: no entries")
	}
	g.Set(true, 2, 1, now)
	if !e.trendEntryAllowed("BUY", now) || e.trendEntryAllowed("SELL", now) {
		t.Fatal("UP: longs only")
	}
	g.Set(false, 1, 2, now)
	if e.trendEntryAllowed("BUY", now) || e.trendEntryAllowed("SELL", now) {
		t.Fatal("DOWN: no entries")
	}
	g.Set(true, 2, 1, now)
	e.cfg.MFTEntriesOff = true
	if e.trendEntryAllowed("BUY", now) {
		t.Fatal("MFT entries off must block even in an UP regime")
	}
}

func TestEntryBlockReason(t *testing.T) {
	e := newExitTestEngine(t, func(c *DryRunConfig) {
		c.ContractSizes = map[string]float64{"BTC": 0.01, "ETH": 0.10}
		c.SpotOnly = false
		c.MaxLeverage = 2
	})
	set := func(btc float64) {
		e.mu.Lock()
		defer e.mu.Unlock()
		e.state.Equity = 200
		e.state.Leverage.EffectiveLeverage = 5 // capped at 2x by MaxLeverage
		e.state.Positions["BTCUSDT"] = &Position{Symbol: "BTCUSDT", MarkPrice: btc}
		e.state.Positions["ETHUSDT"] = &Position{Symbol: "ETHUSDT", MarkPrice: 1700}
	}
	set(30000)
	if got := e.State().EntryBlock; got != "" {
		t.Fatalf("nothing blocks: %q", got)
	}
	set(60000)
	if got := e.State().EntryBlock; got != "BTCUSDT: one contract is $600, the limit is $400" {
		t.Fatalf("contract size: %q", got)
	}
	g := NewTrendGate(48 * time.Hour)
	e.SetTrendGate(g)
	if got := e.State().EntryBlock; !strings.Contains(got, "no fresh daily trend") {
		t.Fatalf("unknown trend: %q", got)
	}
	g.Set(false, 59540, 72836, time.Now())
	if got := e.State().EntryBlock; !strings.Contains(got, "BTC daily close 59540 is not above its 50-day average 72836") {
		t.Fatalf("down trend: %q", got)
	}
	set(30000)
	g.Set(true, 2, 1, time.Now())
	e.SetClockGuard(&fakeClock{ok: false})
	e.cfg.MFTEntriesOff = true
	if got := e.State().EntryBlock; !strings.Contains(got, "entries are switched off; clock: ") {
		t.Fatalf("off and clock: %q", got)
	}
	e.state.Positions["BTCUSDT"].Size = 0.01
	e.state.Positions["BTCUSDT"].MarkPrice = 60000
	if got := e.State().EntryBlock; strings.Contains(got, "BTCUSDT") {
		t.Fatalf("an open position is not a size block: %q", got)
	}
}
