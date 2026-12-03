package main

import (
	"fmt"
	"math"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

// writeCSVs writes 1,000 synthetic daily closes per coin from 2019-01-01.
func writeCSVs(t *testing.T) string {
	dir := t.TempDir()
	for k, c := range []string{"BTC", "ETH", "SOL"} {
		var b strings.Builder
		b.WriteString("t,o,h,l,c,v\n")
		p := 100.0 * float64(k+1)
		for i := 0; i < 1000; i++ {
			d := time.Date(2019, 1, 1, 0, 0, 0, 0, time.UTC).AddDate(0, 0, i).Format("2006-01-02 15:04:05+00:00")
			p *= 1 + 0.03*math.Sin(float64(i)/9+float64(k)) + 0.002
			fmt.Fprintf(&b, "%s,%g,%g,%g,%g,1\n", d, p, p*1.01, p*0.99, p)
		}
		if err := os.WriteFile(filepath.Join(dir, c+"-USD_1D.csv"), []byte(b.String()), 0o644); err != nil {
			t.Fatal(err)
		}
	}
	return dir
}

func TestReplayRefusesTheHoldoutAndChargesTheFee(t *testing.T) {
	dir := writeCSVs(t)
	if _, err := replay(dir, "2020-01-01", "2025-07-01", 0, 0, 0); err == nil {
		t.Fatal("an end date in the holdout must be refused")
	}
	cheap, err := replay(dir, "2020-01-01", "2021-06-30", 0, 0, 0)
	if err != nil {
		t.Fatal(err)
	}
	dear, err := replay(dir, "2020-01-01", "2021-06-30", 80, 5, 0)
	if err != nil {
		t.Fatal(err)
	}
	if _, ok := cheap["E4_btc_eth_4clock_2x"]; ok {
		t.Fatal("E4 must be left out")
	}
	for _, name := range []string{"BH", "T1_spot_1x", "Q42_safe_qd_spot_1x"} {
		c, d := cheap[name].Days, dear[name].Days
		if len(c) == 0 || len(c) != len(d) {
			t.Fatalf("%s: %d vs %d days", name, len(c), len(d))
		}
		if d[len(d)-1].Equity >= c[len(c)-1].Equity {
			t.Fatalf("%s: the fee must lower equity (%v vs %v)", name, d[len(d)-1].Equity, c[len(c)-1].Equity)
		}
	}
	if cheap["BH"].Days[0].Date != "2020-01-01" {
		t.Fatalf("first traded day %s", cheap["BH"].Days[0].Date)
	}
}
