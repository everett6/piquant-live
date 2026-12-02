package trend

import (
	"math"
	"testing"
)

func TestFacts(t *testing.T) {
	if _, ok := Facts(nil); ok {
		t.Fatal("empty history must give no facts")
	}
	// 300 closes: up from 101 to 200 (day 99), down to 50 (day 249), up to 101 (day 299).
	var h []Day
	for i := 0; i < 300; i++ {
		c := 101.0 + float64(i)
		if i >= 100 && i < 250 {
			c = 200 - float64(i-99)
		} else if i >= 250 {
			c = 51 + float64(i-249)
		}
		h = append(h, Day{Date: string(rune('a'+i/26)) + string(rune('a'+i%26)), Close: c})
	}
	f, ok := Facts(h)
	if !ok {
		t.Fatal("expected facts")
	}
	near := func(a, b float64) bool { return math.Abs(a-b) < 1e-9 }
	if f.Close != 101 || f.High != 200 || f.HighDate != h[99].Date || f.Low != 50 || f.LowDate != h[249].Date {
		t.Fatalf("high/low wrong: %+v", f)
	}
	if !near(f.FromHighPct, -49.5) || !near(f.FromLowPct, 102) {
		t.Fatalf("pct wrong: %+v", f)
	}
	if !near(f.SMA50, 76.5) || !near(f.VsSMA50Pct, (101/76.5-1)*100) || f.SMA200 == 0 || f.Days != 300 {
		t.Fatalf("sma wrong: %+v", f)
	}
	short, _ := Facts(h[:40])
	if short.SMA50 != 0 || short.VsSMA50Pct != 0 || short.SMA200 != 0 {
		t.Fatalf("too few closes must leave SMA at 0: %+v", short)
	}
}

func TestTwentyPct(t *testing.T) {
	var h []Day
	for i, c := range []float64{100, 110, 125, 150, 130, 119, 110, 115} {
		h = append(h, Day{Date: string(rune('a' + i)), Close: c})
	}
	if l := TwentyPct(h[:2]); l.State != "" {
		t.Fatalf("no 20%% move yet, got %+v", l)
	}
	if l := TwentyPct(h[:4]); l.State != "BULL" || l.Since != "c" || math.Abs(l.FlipAt-120) > 1e-9 {
		t.Fatalf("expected BULL since c, flip below 120: %+v", l)
	}
	if l := TwentyPct(h); l.State != "BEAR" || l.Since != "f" || math.Abs(l.FlipAt-132) > 1e-9 {
		t.Fatalf("expected BEAR since f, flip above 132 (20%% over the 110 low): %+v", l)
	}
}

func TestSubPhaseMatchesTheHalfwayRule(t *testing.T) {
	// Same closes as research/quant_lab/test_round75.py: D2 [0 0 1 1 1 1 1 -1 -1 -1], D3 [0 0 1 1 1 -1 1 -1 -1 1].
	var h []Day
	for i, c := range []float64{100, 110, 121, 150, 135, 133, 140, 119, 125, 131} {
		h = append(h, Day{Date: string(rune('a' + i)), Close: c})
	}
	want := []string{"", "", "", "", "", "correction", "", "", "", "rally"}
	for k := range h {
		if got := TwentyPct(h[:k+1]).SubPhase; got != want[k] {
			t.Fatalf("day %d: sub-phase %q, want %q", k, got, want[k])
		}
	}
}

func TestRegimeFactsLabelWarmup(t *testing.T) {
	days := func(n int) []Day {
		var h []Day
		for i := 0; i < n; i++ {
			h = append(h, Day{Date: string(rune('a'+i/26/26)) + string(rune('a'+i/26%26)) + string(rune('a'+i%26)),
				Close: 100 + float64(i)})
		}
		return h
	}
	st := &State{History: days(299), SOLHistory: days(300)}
	out := RegimeFacts(st)
	if out["BTC"].Label.State != "" || out["SOL"].Label.State != "" {
		t.Fatalf("too few closes must give no label: %+v", out)
	}
	st = &State{History: days(300), SOLHistory: days(400)}
	out = RegimeFacts(st)
	b, s := out["BTC"].Label, out["SOL"].Label
	if b.State != "BULL" || b.Record == nil || math.Abs(b.Record.Agreement-0.7098) > 1e-9 || len(b.Record.After["BEAR"]) != 4 {
		t.Fatalf("BTC: expected BULL with its measured record: %+v", b)
	}
	if s.State != "BULL" || s.Record != nil {
		t.Fatalf("SOL: expected BULL at 400 closes with no record: %+v", s)
	}
}
