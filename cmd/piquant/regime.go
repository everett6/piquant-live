package main

import (
	"encoding/json"
	"flag"
	"fmt"
	"io"
	"path/filepath"
	"sort"

	"piquant-live/internal/trend"
)

// runRegimeCommand prints plain market facts per coin. PREREG73 found no bull/bear detector worth showing.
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
	}
	_, err = fmt.Fprintln(w, trend.RegimeNote)
	return err
}
