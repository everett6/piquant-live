// Command trendreplay runs the live trend ledgers (internal/trend) over past daily closes at a chosen cost, for
// PREREG76. Only FeeBps, SlipBps and FundingBpsH are overwritten; every rule is the live code's. Closes on or after
// 2025-07-01 (the holdout) are dropped while the files are parsed and an end date there is refused.
//
//	go run ./research/quant_lab/trendreplay -start 2021-09-01 -end 2025-06-30 -fee 80 -slip 5 -out sel_base.json
package main

import (
	"encoding/csv"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"os"
	"path/filepath"
	"strconv"

	"piquant-live/internal/trend"
)

const holdout = "2025-07-01"

type ledgerOut struct {
	Variant trend.Variant  `json:"variant"`
	Days    []trend.DayRec `json:"days"`
}

func readCloses(path string) ([]trend.Day, error) {
	f, err := os.Open(path)
	if err != nil {
		return nil, err
	}
	defer f.Close()
	rows, err := csv.NewReader(f).ReadAll()
	if err != nil {
		return nil, err
	}
	if len(rows) == 0 || len(rows[0]) < 5 || rows[0][0] != "t" || rows[0][4] != "c" {
		return nil, fmt.Errorf("%s: want header t,o,h,l,c,...", path)
	}
	var out []trend.Day
	for _, r := range rows[1:] {
		if len(r) < 5 || len(r[0]) < 10 {
			continue
		}
		d := r[0][:10]
		if d >= holdout {
			continue // never kept: holdout lock
		}
		num := func(s string) float64 { x, _ := strconv.ParseFloat(s, 64); return x }
		out = append(out, trend.Day{Date: d, Open: num(r[1]), High: num(r[2]), Low: num(r[3]), Close: num(r[4])})
	}
	return out, nil
}

func split(days []trend.Day, start, end string) (pre, win []trend.Day) {
	for _, d := range days {
		switch {
		case d.Date < start:
			pre = append(pre, d)
		case d.Date <= end:
			win = append(win, d)
		}
	}
	return pre, win
}

func replay(dir, start, end string, fee, slip, funding float64) (map[string]ledgerOut, error) {
	if end >= holdout || start > end {
		return nil, errors.New("refusing: need start <= end < " + holdout)
	}
	var series [3][]trend.Day
	for i, c := range []string{"BTC", "ETH", "SOL"} {
		d, err := readCloses(filepath.Join(dir, c+"-USD_1D.csv"))
		if err != nil {
			return nil, err
		}
		series[i] = d
	}
	saved := append([]trend.Variant(nil), trend.Variants...)
	defer copy(trend.Variants, saved)
	for i := range trend.Variants {
		trend.Variants[i].FeeBps, trend.Variants[i].SlipBps, trend.Variants[i].FundingBpsH = fee, slip, funding
	}
	st := trend.NewState(start)
	preB, winB := split(series[0], start, end)
	preE, winE := split(series[1], start, end)
	preS, winS := split(series[2], start, end)
	st.Seed(preB)
	st.SeedETH(preE)
	st.SeedSOL(preS)
	eth, sol := map[string]trend.Day{}, map[string]trend.Day{}
	for _, d := range winE {
		eth[d.Date] = d
	}
	for _, d := range winS {
		sol[d.Date] = d
	}
	for _, d := range winB { // live order: BTC, then ETH, then SOL for the same completed day
		st.Advance([]trend.Day{d})
		if e, ok := eth[d.Date]; ok {
			st.AdvanceETH([]trend.Day{e})
		}
		if s, ok := sol[d.Date]; ok {
			st.AdvanceSOL([]trend.Day{s})
		}
	}
	out := map[string]ledgerOut{}
	for name, l := range st.Ledgers {
		if !l.Variant.Clocks { // E4 needs 6-hour bars (AdvanceGrid); left out by PREREG76
			out[name] = ledgerOut{Variant: l.Variant, Days: l.Days}
		}
	}
	return out, nil
}

func main() {
	home, _ := os.UserHomeDir()
	dir := flag.String("dir", filepath.Join(home, "piquant-collect", "daily_csv"), "daily CSV directory")
	start := flag.String("start", "", "first day traded (YYYY-MM-DD)")
	end := flag.String("end", "", "last day traded, before "+holdout)
	fee := flag.Float64("fee", 0, "fee, bps per unit of turnover")
	slip := flag.Float64("slip", 0, "slippage, bps per unit of turnover")
	funding := flag.Float64("funding", 0, "funding, bps per hour per unit of position")
	outPath := flag.String("out", "", "output JSON")
	flag.Parse()
	res, err := replay(*dir, *start, *end, *fee, *slip, *funding)
	if err == nil {
		var b []byte
		if b, err = json.Marshal(res); err == nil {
			err = os.WriteFile(*outPath, b, 0o644)
		}
	}
	if err != nil {
		fmt.Fprintln(os.Stderr, "trendreplay:", err)
		os.Exit(1)
	}
}
