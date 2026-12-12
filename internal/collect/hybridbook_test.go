package collect

import (
	"compress/gzip"
	"encoding/json"
	"math"
	"os"
	"path/filepath"
	"sort"
	"testing"
	"time"
)

func writeGzJSON(t *testing.T, path string, rows []any) {
	t.Helper()
	if err := os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
		t.Fatal(err)
	}
	f, err := os.Create(path)
	if err != nil {
		t.Fatal(err)
	}
	zw := gzip.NewWriter(f)
	enc := json.NewEncoder(zw)
	for _, r := range rows {
		if err := enc.Encode(r); err != nil {
			t.Fatal(err)
		}
	}
	if err := zw.Close(); err != nil {
		t.Fatal(err)
	}
	if err := f.Close(); err != nil {
		t.Fatal(err)
	}
}

// book at mid 100 with level k at (k+1) bps from mid on each side, size k+1.
func synthBook(t int64, mid float64) BookRow {
	r := BookRow{T: t}
	for k := 0; k < 3; k++ {
		off := float64(k+1) / 1e4
		r.B = append(r.B, [2]float64{mid * (1 - off), float64(k + 1)})
		r.A = append(r.A, [2]float64{mid * (1 + off), float64(k + 1)})
	}
	return r
}

func TestFillBookGapsEstimatesOnlyTheMissingSecondsFromTrades(t *testing.T) {
	dir := t.TempDir()
	day := time.Date(2026, 12, 10, 0, 0, 0, 0, time.UTC)
	prev := day.AddDate(0, 0, -1)
	var rows []any
	for s := int64(0); s < 7000; s++ { // previous day: the profile
		rows = append(rows, synthBook(prev.UnixMilli()+s*1000, 100))
	}
	writeGzJSON(t, filepath.Join(dir, "book", "X", "2026-12-09.jsonl.gz"), rows)
	rows = rows[:0]
	gapFrom, gapTo := day.UnixMilli()+100_000, day.UnixMilli()+160_000 // real books stop for 60 s
	for ts := day.UnixMilli(); ts < day.UnixMilli()+300_000; ts += 1000 {
		if ts <= gapFrom || ts >= gapTo {
			rows = append(rows, synthBook(ts, 100))
		}
	}
	writeGzJSON(t, filepath.Join(dir, "book", "X", "2026-12-10.jsonl.gz"), rows)
	// trades only come back from the REST backfill: a taker buy at 200 inside the gap
	writeGzJSON(t, filepath.Join(dir, "ticks_backfill", "X", "2026-12-10.jsonl.gz"), []any{
		TradeRow{T: gapFrom + 10_500, P: 200, S: 1, Side: "b", ID: 1},
	})
	got, err := FillBookGaps(dir, "", "", day.AddDate(0, 0, 2))
	if err != nil {
		t.Fatal(err)
	}
	var est []HybridBookRow
	if err := ReadRows(filepath.Join(dir, "book_hybrid", "X", "2026-12-10.jsonl.gz"), func(b []byte) error {
		var r HybridBookRow
		est = append(est, r)
		return json.Unmarshal(b, &est[len(est)-1])
	}); err != nil {
		t.Fatal(err)
	}
	// estimates start the second after the trade (110.5 s), skip the seconds that have real books, and after the
	// last real book (299 s) stop once the trade is hybridMaxAge old (410.5 s)
	if got["X"] != len(est) || len(est) == 0 {
		t.Fatalf("written %v, read %d rows", got, len(est))
	}
	for _, r := range est {
		inGap := r.T > gapFrom && r.T < gapTo
		afterReal := r.T > day.UnixMilli()+299_000 && r.T <= gapFrom+10_500+hybridMaxAge
		if !r.Est || !(inGap || afterReal) || r.T < gapFrom+10_500 {
			t.Fatalf("row at %d ms outside the missing seconds after the trade (est=%v)", r.T-day.UnixMilli(), r.Est)
		}
		if math.Abs(r.A[0][0]-200) > 1e-9 || len(r.B) != 3 || math.Abs(r.B[0][0]-200/1.0001*0.9999) > 1e-9 ||
			r.B[2][1] != 3 {
			t.Fatalf("book %+v: the buy should sit on the ask, levels and sizes from the profile", r.BookRow)
		}
	}
	if est[0].T != gapFrom+11_000 {
		t.Fatalf("first estimate at %d ms, want the first whole second after the trade", est[0].T-day.UnixMilli())
	}
	// a rerun with nothing changed rewrites nothing
	if again, _ := FillBookGaps(dir, "", "", day.AddDate(0, 0, 2)); len(again) != 0 {
		t.Fatalf("rerun wrote %v", again)
	}
}

// TestHybridBookAccuracyOnRecordedDays hides 30-minute windows of real books on a recorded day, estimates them from
// that day's trades, and compares with the hidden books and with holding the last real book (the naive fill).
//
//	PIQUANT_COLLECT_DIR=$HOME/piquant-collect PIQUANT_HYBRID_STREAM=BTC-USD PIQUANT_HYBRID_DAY=2026-12-10 \
//	  go test ./internal/collect -run TestHybridBookAccuracy -v
func TestHybridBookAccuracyOnRecordedDays(t *testing.T) {
	dir := os.Getenv("PIQUANT_COLLECT_DIR")
	if dir == "" {
		t.Skip("set PIQUANT_COLLECT_DIR to a recorder directory")
	}
	stream, d := os.Getenv("PIQUANT_HYBRID_STREAM"), os.Getenv("PIQUANT_HYBRID_DAY")
	day, err := time.Parse("2006-01-02", d)
	if err != nil {
		t.Fatal(err)
	}
	prof, err := profileFromBooks(filepath.Join(dir, "book", stream, day.AddDate(0, 0, -1).Format("2006-01-02")+".jsonl.gz"))
	if err != nil || prof.Levels == 0 {
		t.Fatalf("profile: %v %+v", err, prof)
	}
	real := map[int64]BookRow{}
	_, _ = readRowsTolerant(filepath.Join(dir, "book", stream, d+".jsonl.gz"), func(b []byte) {
		var r BookRow
		if json.Unmarshal(b, &r) == nil && len(r.B) >= 5 && len(r.A) >= 5 {
			real[r.T/1000] = r
		}
	})
	trades, err := readTrades(filepath.Join(dir, "ticks", stream, d+".jsonl.gz"))
	if err != nil {
		t.Fatal(err)
	}
	mid := func(r BookRow) float64 { return (r.B[0][0] + r.A[0][0]) / 2 }
	depth := func(r BookRow) float64 { // top-5 notional, both sides
		n := 0.0
		for k := 0; k < 5 && k < len(r.B) && k < len(r.A); k++ {
			n += r.B[k][0]*r.B[k][1] + r.A[k][0]*r.A[k][1]
		}
		return n
	}
	var midE, midH, depE, depH, sprE, sprR []float64
	d0 := day.Unix()
	for w := d0 + 1800; w+1800 < d0+86400; w += 3600 { // 23 windows: hh:30 to hh+1:00
		held, ok := real[w-1]
		if !ok {
			continue
		}
		var keep []int64
		for s := range real {
			if s < w || s >= w+1800 {
				keep = append(keep, real[s].T)
			}
		}
		sort.Slice(keep, func(i, j int) bool { return keep[i] < keep[j] })
		for _, e := range estimateGapBooks(prof, keep, map[int64]BookRow{held.T: held}, trades, day.UnixMilli(), day.AddDate(0, 0, 1).UnixMilli()) {
			s := e.T / 1000
			r, ok := real[s]
			if !ok || s < w || s >= w+1800 {
				continue
			}
			m := mid(r)
			midE, midH = append(midE, math.Abs(mid(e.BookRow)-m)/m*1e4), append(midH, math.Abs(mid(held)-m)/m*1e4)
			depE, depH = append(depE, math.Abs(depth(e.BookRow)/depth(r)-1)), append(depH, math.Abs(depth(held)/depth(r)-1))
			sprE, sprR = append(sprE, (e.A[0][0]-e.B[0][0])/m*1e4), append(sprR, (r.A[0][0]-r.B[0][0])/m*1e4)
		}
	}
	if len(midE) < 1000 {
		t.Fatalf("only %d compared seconds", len(midE))
	}
	t.Logf("%s %s: %d hidden seconds; profile %d levels from %d rows", stream, d, len(midE), prof.Levels, prof.Rows)
	t.Logf("mid error bps (median): hybrid %.2f, hold last book %.2f", median(midE), median(midH))
	t.Logf("top-5 depth error (median |est/real-1|): hybrid %.2f, hold last book %.2f", median(depE), median(depH))
	t.Logf("spread bps (median): hybrid %.3f, real %.3f", median(sprE), median(sprR))
	if median(midE) >= median(midH) {
		t.Errorf("hybrid mid is no better than holding the last book")
	}
}
