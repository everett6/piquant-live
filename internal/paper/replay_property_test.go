package paper

import (
	"fmt"
	"math"
	"math/rand"
	"os"
	"testing"

	"piquant-live/internal/engine"
)

func flushJournal(e *DryRunEngine) {
	if e.journalCh != nil {
		close(e.journalCh)
		e.journalWg.Wait()
		e.journalCh = nil
	}
}

func near(a, b float64) bool { return math.Abs(a-b) <= 1e-7*(1+math.Abs(a)+math.Abs(b)) }

func diffState(tag string, live, rb *DryRunState, flat bool) []string {
	var d []string
	chk := func(n string, a, b float64) {
		if !near(a, b) {
			d = append(d, fmt.Sprintf("%s %s live=%.10g rebuilt=%.10g", tag, n, a, b))
		}
	}
	chk("Cash", live.Cash, rb.Cash)
	chk("RealizedPnL", live.RealizedPnL, rb.RealizedPnL)
	if flat {
		chk("Equity", live.Equity, rb.Equity)
	}
	chk("WinRate", live.WinRate, rb.WinRate)
	for _, c := range []struct {
		n    string
		a, b int64
	}{{"TotalTrades", live.TotalTrades, rb.TotalTrades}, {"Wins", live.WinningTrades, rb.WinningTrades},
		{"Losses", live.LosingTrades, rb.LosingTrades}, {"LastJournalSeq", int64(live.LastJournalSeq), int64(rb.LastJournalSeq)}} {
		if c.a != c.b {
			d = append(d, fmt.Sprintf("%s %s live=%d rebuilt=%d", tag, c.n, c.a, c.b))
		}
	}
	for sym, lp := range live.Positions {
		rp := rb.Positions[sym]
		if rp == nil {
			rp = &Position{}
		}
		chk(sym+".Size", lp.Size, rp.Size)
		chk(sym+".AvgEntry", lp.AvgEntryPrice, rp.AvgEntryPrice)
		chk(sym+".EntryFees", lp.EntryFeesUSDT, rp.EntryFeesUSDT)
		chk(sym+".OpenRT", lp.OpenRoundTripPnL, rp.OpenRoundTripPnL)
		chk(sym+".OpenCloseNotional", lp.OpenCloseNotional, rp.OpenCloseNotional)
		chk(sym+".RealizedPnL", lp.RealizedPnL, rp.RealizedPnL)
		chk(sym+".Volume", lp.TotalVolumeUSDT, rp.TotalVolumeUSDT)
		chk(sym+".PeakPrice", lp.PeakPrice, rp.PeakPrice)
		if lp.TotalTrades != rp.TotalTrades || lp.MakerTrades != rp.MakerTrades || lp.TakerTrades != rp.TakerTrades {
			d = append(d, fmt.Sprintf("%s %s trades live=%d/%d/%d rebuilt=%d/%d/%d", tag, sym, lp.TotalTrades, lp.MakerTrades, lp.TakerTrades, rp.TotalTrades, rp.MakerTrades, rp.TakerTrades))
		}
	}
	return d
}

func TestJournalReplayMatchesLiveEngine(t *testing.T) {
	seen := map[string]string{}
	for seed := int64(0); seed < 150; seed++ {
		rng := rand.New(rand.NewSource(seed))
		eng := newExitTestEngine(t, func(c *DryRunConfig) { c.CleanReset = false })
		syms := []string{"BTCUSDT", "ETHUSDT"}
		n := 3 + rng.Intn(25)
		ckAt := rng.Intn(n)
		var log []string
		for i := 0; i < n; i++ {
			sym := syms[rng.Intn(2)]
			px := 100 + rng.Float64()*50
			eng.mu.Lock()
			pos := eng.state.Positions[sym]
			if pos == nil {
				pos = &Position{Symbol: sym}
				eng.state.Positions[sym] = pos
			}
			sz := pos.Size
			pos.MarkPrice = px
			switch op := rng.Intn(8); {
			case op <= 2: // maker open/add
				side := []string{"BUY", "SELL"}[rng.Intn(2)]
				q := 0.1 + rng.Float64()
				log = append(log, fmt.Sprintf("maker %s %s %.3f@%.2f", sym, side, q, px))
				eng.executeMakerFillLocked(sym, px, q, side, 0, "t")
			case op == 3 && sz != 0: // partial exit via maker
				side := "SELL"
				if sz < 0 {
					side = "BUY"
				}
				q := math.Abs(sz) * (0.2 + 0.5*rng.Float64())
				log = append(log, fmt.Sprintf("maker-partial %s %s %.3f@%.2f", sym, side, q, px))
				eng.executeMakerFillLocked(sym, px, q, side, 0, "t")
			case op == 4 && sz != 0: // flip
				side := "SELL"
				if sz < 0 {
					side = "BUY"
				}
				q := math.Abs(sz) + 0.1 + rng.Float64()
				log = append(log, fmt.Sprintf("flip %s %s %.3f@%.2f", sym, side, q, px))
				eng.executeMakerFillLocked(sym, px, q, side, 0, "t")
			case op == 5:
				al := rng.Float64()*20 - 10
				log = append(log, fmt.Sprintf("taker %s alpha %.2f@%.2f", sym, al, px))
				eng.simulateTakerFillLocked(sym, px, al)
			case op == 6:
				log = append(log, fmt.Sprintf("takerExit %s", sym))
				eng.takerExitLocked(sym, px-0.01, px+0.01, px, "TEST")
			case op == 7:
				log = append(log, "flatten")
				eng.emergencyFlattenLocked("test")
			}
			eng.mu.Unlock()
			if i == ckAt {
				if err := eng.saveCheckpoint(); err != nil {
					t.Fatal(err)
				}
				log = append(log, "CHECKPOINT")
			}
		}
		flushJournal(eng)
		flat := true
		for _, p := range eng.state.Positions {
			if p.Size != 0 {
				flat = false
			}
		}
		rb, err := eng.recoverStateFromJournal()
		if err != nil {
			if eng.state.TotalTrades == 0 {
				continue
			}
			t.Fatal(err)
		}
		report := func(ds []string) {
			for _, s := range ds {
				key := s[:len(s)-0]
				k := ""
				for _, f := range []string{"Cash", "RealizedPnL", "Equity", "PeakEquity", "MaxDrawdownPct", "WinRate", "TotalTrades", "Wins", "Losses", "LastJournalSeq", ".Size", ".AvgEntry", ".EntryFees", ".OpenRT", ".OpenCloseNotional", ".Volume", ".PeakPrice", "trades"} {
					if contains(s, f) {
						k = f
						break
					}
				}
				k = key[:5] + "|" + k
				if old, ok := seen[k]; !ok || len(log) < len(old) {
					seen[k] = fmt.Sprintf("seed %d n=%d: %s\n   ops=%v", seed, len(log), s, log)
				}
			}
		}
		report(diffState("RECOVER", &eng.state, rb, flat))

		// checkpoint + replay path: fresh engine on same dir
		cfg2 := eng.cfg
		eng2, err := NewDryRunEngine(cfg2, engine.NewSPSCRing(64), nil)
		if err != nil {
			t.Fatal(err)
		}
		flushJournal(eng2)
		report(diffState("CKPT", &eng.state, &eng2.state, flat))
		_ = os.Remove(cfg2.JournalFile)
	}
	for _, v := range seen {
		t.Log(v)
	}
	if len(seen) > 0 {
		t.Fail()
	}
}

func contains(s, sub string) bool {
	for i := 0; i+len(sub) <= len(s); i++ {
		if s[i:i+len(sub)] == sub {
			return true
		}
	}
	return false
}
