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
