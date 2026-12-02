package backtest

import (
	"math"
	"os"
	"testing"
	"time"
)

// syntheticBars makes a wavy price path, so trends, regimes and breaker trips all occur.
func syntheticBars(n int) []HistoricalBar {
	bars := make([]HistoricalBar, n)
	price, day := 100.0, time.Date(2020, 1, 1, 0, 0, 0, 0, time.UTC)
	for i := range bars {
		ret := 0.03 * math.Sin(float64(i)/4)
		next := price * (1 + ret)
		bars[i] = HistoricalBar{
			Date: day.AddDate(0, 0, i).Format("2006-01-02"),
			Open: price, Close: next,
			High: math.Max(price, next) * 1.002, Low: math.Min(price, next) * 0.998,
			Volume: 1e6, QuoteVol: 1e6 * next,
		}
		price = next
	}
	return bars
}

func TestHistoricalSimPositionIgnoresItsOwnBar(t *testing.T) {
	sim := NewHistoricalSimulator(DefaultSimulationConfig())
	run := func(bars []HistoricalBar) SimulationResult {
		return sim.RunSimulation(bars, nil, ModeFull15YearCompounded, "")
	}
	for n := 25; n <= 80; n++ {
		a, b := syntheticBars(n), syntheticBars(n)
		last := &b[n-1]
		last.Close, last.Low, last.QuoteVol = last.Open*0.5, last.Open*0.4, 1000
		ra, rb := run(a), run(b)
		pa, pb := ra.DailyEquityCurve[len(ra.DailyEquityCurve)-1], rb.DailyEquityCurve[len(rb.DailyEquityCurve)-1]
		if pa.Regime != pb.Regime || pa.CircuitState != pb.CircuitState || ra.TotalVolumeUSD != rb.TotalVolumeUSD {
			t.Fatalf("bar %d changed its own position: %+v/%v vs %+v/%v", n, pa, ra.TotalVolumeUSD, pb, rb.TotalVolumeUSD)
		}
	}
	// A crash on a day held long must cost its full size, not a capped 1.5 %.
	a := syntheticBars(31)
	for i := range a {
		a[i].Open = 100 + float64(i)
		a[i].Close, a[i].High, a[i].Low = a[i].Open+1, a[i].Open+1, a[i].Open
	}
	a[30].Close, a[30].Low = a[30].Open*0.5, a[30].Open*0.5
	res := run(a)
	if d := res.DailyEquityCurve[len(res.DailyEquityCurve)-1]; d.CircuitState != "NORMAL" || d.DailyReturnPct > -40 {
		t.Fatalf("a 50 %% loss while long and NORMAL gave %s %.2f %%", d.CircuitState, d.DailyReturnPct)
	}
}

func TestHistoricalReportFiles(t *testing.T) {
	bars := syntheticBars(60)
	r1, r2, r3, r4, err := NewHistoricalSimulator(DefaultSimulationConfig()).RunAllModes(bars, nil)
	if err != nil {
		t.Fatal(err)
	}
	md, js, err := GenerateFullReport(t.TempDir(), r1, r2, r3, r4)
	if err != nil {
		t.Fatal(err)
	}
	for _, p := range []string{md, js} {
		if st, err := os.Stat(p); err != nil || st.Size() == 0 {
			t.Fatalf("report %s missing or empty", p)
		}
	}
}
