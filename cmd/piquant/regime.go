package main

import (
	"encoding/json"
	"flag"
	"fmt"
	"io"
	"path/filepath"
	"sort"
	"strings"

	"piquant-live/internal/trend"
)

// runRegimeCommand prints market facts and the 20% rule label with its measured record per coin (PREREG73, PREREG74).
func runRegimeCommand(args []string, w io.Writer) error {
	fs := flag.NewFlagSet("regime", flag.ContinueOnError)
	dir := fs.String("dir", defaultTrendDir(), "trend state directory")
	asJSON := fs.Bool("json", false, "print JSON")
	if err := fs.Parse(args); err != nil {
		return err
	}
	path := filepath.Join(*dir, "trend_state.json")
	st, err := trend.Load(path)
	if err != nil {
		return err
	}
	if st == nil {
		return fmt.Errorf("no trend state at %s", path)
	}
	coins := trend.RegimeFacts(st)
	if *asJSON {
		enc := json.NewEncoder(w)
		enc.SetIndent("", "  ")
		return enc.Encode(map[string]any{"note": trend.RegimeNote, "coins": coins})
	}
	vs := func(p, s float64) string {
		if s == 0 {
			return "n/a"
		}
		return fmt.Sprintf("%+.1f%%", p)
	}
	names := make([]string, 0, len(coins))
	for c := range coins {
		names = append(names, c)
	}
	sort.Strings(names)
	for _, c := range names {
		f := coins[c]
		fmt.Fprintf(w, "%s %s close %.2f  vs SMA50 %s  vs SMA200 %s\n", c, f.Date, f.Close,
			vs(f.VsSMA50Pct, f.SMA50), vs(f.VsSMA200Pct, f.SMA200))
		fmt.Fprintf(w, "    %+.1f%% from the %d-day high %.2f (%s), %+.1f%% from the low %.2f (%s)\n",
			f.FromHighPct, f.Days, f.High, f.HighDate, f.FromLowPct, f.Low, f.LowDate)
		writeLabel(w, c, f)
	}
	_, err = fmt.Fprintln(w, trend.RegimeNote)
	return err
}

func writeLabel(w io.Writer, coin string, f trend.MarketFacts) {
	l := f.Label
	if l.State == "" {
		fmt.Fprintf(w, "    20%% rule: no label yet (no confirmed 20%% move, or %d closes are too few)\n", f.Days)
		return
	}
	next, side := "BULL", "above"
	if l.State == "BULL" {
		next, side = "BEAR", "below"
	}
	fmt.Fprintf(w, "    20%% rule: %s since %s; turns %s on a close %s %.2f\n", l.State, l.Since, next, side, l.FlipAt)
	switch l.SubPhase {
	case "correction":
		hi := l.FlipAt / 0.8
		fmt.Fprintf(w, "    in a correction: %.1f%% below the high %.2f since the turn, past halfway (10.6%%) to BEAR\n",
			(1-f.Close/hi)*100, hi)
	case "rally":
		lo := l.FlipAt / 1.2
		fmt.Fprintf(w, "    in a rally: %.1f%% above the low %.2f since the turn, past halfway (9.5%%) to BULL\n",
			(f.Close/lo-1)*100, lo)
	}
	r := l.Record
	if r == nil {
		fmt.Fprintf(w, "    no past record measured for %s\n", coin)
		return
	}
	fmt.Fprintf(w, "    past record: matched hindsight bull/bear periods on %.0f%% of days, median %.0f days late, "+
		"%d of %d flips undone within 30 days\n", r.Agreement*100, r.LagMedianDays, r.FalseFlips30d, r.Flips)
	var up, same []string
	for _, s := range r.After[l.State] {
		span := fmt.Sprintf("%d days", s.H)
		switch {
		case s.H == 1:
			span = "1 day"
		case s.H%30 == 0:
			span = fmt.Sprintf("%d days (%d mo)", s.H, s.H/30)
		}
		up = append(up, fmt.Sprintf("%s %.0f%%", span, s.Up*100))
		same = append(same, fmt.Sprintf("%s %.0f%%", span, s.Same*100))
	}
	fmt.Fprintf(w, "    after past %s days, price was higher: %s\n", l.State, strings.Join(up, " | "))
	fmt.Fprintf(w, "    and the label was still %s: %s\n", l.State, strings.Join(same, " | "))
}
