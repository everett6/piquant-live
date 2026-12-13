package collect

import (
	"bufio"
	"bytes"
	"compress/gzip"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"sort"
	"strconv"
	"strings"
	"time"
)

// Hybrid L2. The recorder writes a top-10 book every second while it is online. When the internet is off (most
// nights at home) there is no book, but the trades come back from free REST history (ticks_backfill). FillBookGaps
// estimates the missing seconds from market data alone: the last trade gives the touch (a taker buy lifted the
// ask, a taker sell hit the bid), a profile measured on the PREVIOUS day's real books of the same stream gives each
// level's distance from mid, and each level's size is the average of the profile's median and the last real book
// before the gap. Rows go to a separate tree, book_hybrid/<stream>/<day>.jsonl.gz, with est=true; book/ is only
// read. Real rows plus these rows, sorted by t, are the hybrid L2 series.
//
// Checked 2026-12-12 on 14 recorded stream-days (TestHybridBookAccuracyOnRecordedDays, 30-minute windows hidden):
// median mid error 0.01-0.91 bps against 15-24 bps for holding the last real book; median top-5 depth error 0.345
// on average against 0.388 (holding the last book), 0.45 (profile sizes alone) and 0.43 (geometric mean, which
// sums low). shortcut: sizes do not follow trade activity inside a gap; a 9-hour gap keeps its first sizes.

const (
	hybridLevels = 10
	hybridMinGap = 5_000   // ms between two real books before the seconds between them are filled
	hybridMaxAge = 300_000 // ms: an older trade no longer says where the book is
	hybridMinCal = 600     // sampled real rows the previous day needs for a profile
)

// BookProfile is a stream's typical book: median distance of each level from mid (bps) and median size.
type BookProfile struct {
	BidOff, AskOff [hybridLevels]float64
	BidSz, AskSz   [hybridLevels]float64
	Levels         int // levels present in at least half the sampled rows
	Rows           int // sampled rows
}

// HybridBookRow is an estimated book; Est marks it as not recorded.
type HybridBookRow struct {
	BookRow
	Est bool `json:"est"`
}

type hybTrade struct {
	t   int64
	p   float64
	buy bool
}

func median(x []float64) float64 {
	if len(x) == 0 {
		return 0
	}
	sort.Float64s(x)
	return x[len(x)/2]
}

// profileFromBooks measures a BookProfile on one book day file, from every 10th row.
func profileFromBooks(path string) (BookProfile, error) {
	var bo, ao, bs, as [hybridLevels][]float64
	n := 0
	_, err := readRowsTolerant(path, func(line []byte) {
		if n++; n%10 != 0 {
			return
		}
		var r BookRow
		if json.Unmarshal(line, &r) != nil || len(r.B) == 0 || len(r.A) == 0 {
			return
		}
		mid := (r.B[0][0] + r.A[0][0]) / 2
		if !(mid > 0) || r.A[0][0] < r.B[0][0] {
			return
		}
		for k := 0; k < hybridLevels && k < len(r.B); k++ {
			bo[k], bs[k] = append(bo[k], (mid-r.B[k][0])/mid*1e4), append(bs[k], r.B[k][1])
		}
		for k := 0; k < hybridLevels && k < len(r.A); k++ {
			ao[k], as[k] = append(ao[k], (r.A[k][0]-mid)/mid*1e4), append(as[k], r.A[k][1])
		}
	})
	p := BookProfile{Rows: len(bo[0])}
	for k := 0; k < hybridLevels && 2*len(bo[k]) >= p.Rows && 2*len(ao[k]) >= p.Rows && p.Rows > 0; k++ {
		p.BidOff[k], p.AskOff[k] = median(bo[k]), median(ao[k])
		p.BidSz[k], p.AskSz[k] = median(bs[k]), median(as[k])
		p.Levels = k + 1
	}
	return p, err
}

// bookTimes returns the sorted t of every row in a book day file (missing file: none).
func bookTimes(path string) ([]int64, error) {
	var ts []int64
	if _, err := os.Stat(path); err != nil {
		return nil, nil
	}
	_, err := readRowsTolerant(path, func(line []byte) {
		if rest, ok := bytes.CutPrefix(line, []byte(`{"t":`)); ok { // the recorder's field order; json is 30x slower
			if i := bytes.IndexByte(rest, ','); i > 0 {
				if t, err := strconv.ParseInt(string(rest[:i]), 10, 64); err == nil {
					ts = append(ts, t)
					return
				}
			}
		}
		var r struct {
			T int64 `json:"t"`
		}
		if json.Unmarshal(line, &r) == nil && r.T > 0 {
			ts = append(ts, r.T)
		}
	})
	sort.Slice(ts, func(i, j int) bool { return ts[i] < ts[j] })
	return ts, err
}

// readTrades returns the trades of the given files sorted by time (missing files are skipped).
func readTrades(paths ...string) ([]hybTrade, error) {
	var out []hybTrade
	for _, p := range paths {
		if _, err := os.Stat(p); err != nil {
			continue
		}
		if _, err := readRowsTolerant(p, func(line []byte) {
			var r TradeRow
			if json.Unmarshal(line, &r) == nil && r.T > 0 && r.P > 0 {
				out = append(out, hybTrade{r.T, r.P, r.Side == "b"})
			}
		}); err != nil {
			return nil, err
		}
	}
	sort.SliceStable(out, func(i, j int) bool { return out[i].t < out[j].t })
	return out, nil
}

// gapStarts returns the real book times followed by a gap of more than hybridMinGap.
func gapStarts(bookTs []int64, dayEnd int64) map[int64]bool {
	out := map[int64]bool{}
	for i, t := range bookTs {
		next := dayEnd
		if i+1 < len(bookTs) {
			next = bookTs[i+1]
		}
		if next-t > hybridMinGap {
			out[t] = true
		}
	}
	return out
}

// bookRowsAt returns the rows of a book day file whose t is in want.
func bookRowsAt(path string, want map[int64]bool) (map[int64]BookRow, error) {
	out := map[int64]BookRow{}
	if len(want) == 0 {
		return out, nil
	}
	_, err := readRowsTolerant(path, func(line []byte) {
		var r BookRow
		if rest, ok := bytes.CutPrefix(line, []byte(`{"t":`)); ok {
			if i := bytes.IndexByte(rest, ','); i > 0 {
				if t, err := strconv.ParseInt(string(rest[:i]), 10, 64); err == nil && !want[t] {
					return
				}
			}
		}
		if json.Unmarshal(line, &r) == nil && want[r.T] {
			out[r.T] = r
		}
	})
	return out, err
}

// estimateGapBooks returns one row per whole second inside each gap of more than hybridMinGap between real book
// times (the day's edges count as real rows), built from the last trade at or before that second. held holds the
// real book at the start of each gap, where there is one.
func estimateGapBooks(prof BookProfile, bookTs []int64, held map[int64]BookRow, trades []hybTrade, dayStart, dayEnd int64) []HybridBookRow {
	if prof.Levels == 0 {
		return nil
	}
	edges := make([]int64, 0, len(bookTs)+2)
	edges = append(append(append(edges, dayStart-1000), bookTs...), dayEnd)
	var out []HybridBookRow
	j := 0
	for i := 1; i < len(edges); i++ {
		prev, next := edges[i-1], edges[i]
		if next-prev <= hybridMinGap {
			continue
		}
		var bidSz, askSz [hybridLevels]float64
		h := held[prev]
		for k := 0; k < prof.Levels; k++ {
			bidSz[k], askSz[k] = prof.BidSz[k], prof.AskSz[k]
			if k < len(h.B) && h.B[k][1] > 0 {
				bidSz[k] = (bidSz[k] + h.B[k][1]) / 2
			}
			if k < len(h.A) && h.A[k][1] > 0 {
				askSz[k] = (askSz[k] + h.A[k][1]) / 2
			}
		}
		for t := (prev/1000 + 1) * 1000; t <= next-1000; t += 1000 {
			for j < len(trades) && trades[j].t <= t {
				j++
			}
			if j == 0 || t-trades[j-1].t > hybridMaxAge {
				continue
			}
			last := trades[j-1]
			mid := last.p / (1 - prof.BidOff[0]/1e4) // a taker sell hit the bid
			if last.buy {
				mid = last.p / (1 + prof.AskOff[0]/1e4) // a taker buy lifted the ask
			}
			r := HybridBookRow{BookRow: BookRow{T: t, B: make([][2]float64, prof.Levels), A: make([][2]float64, prof.Levels)}, Est: true}
			for k := 0; k < prof.Levels; k++ {
				r.B[k] = [2]float64{mid * (1 - prof.BidOff[k]/1e4), bidSz[k]}
				r.A[k] = [2]float64{mid * (1 + prof.AskOff[k]/1e4), askSz[k]}
			}
			out = append(out, r)
		}
	}
	return out
}

// writeGzRows replaces path with rows as gzip JSON lines (temp file + rename, so a reader never sees half a file).
func writeGzRows(path string, rows []HybridBookRow) error {
	if err := os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
		return err
	}
	f, err := os.CreateTemp(filepath.Dir(path), filepath.Base(path)+".tmp-*")
	if err != nil {
		return err
	}
	defer os.Remove(f.Name()) // no-op after the rename
	zw := gzip.NewWriter(f)
	bw := bufio.NewWriter(zw)
	enc := json.NewEncoder(bw)
	for _, r := range rows {
		if err := enc.Encode(r); err != nil {
			f.Close()
			return err
		}
	}
	if err := bw.Flush(); err != nil {
		f.Close()
		return err
	}
	if err := zw.Close(); err != nil {
		f.Close()
		return err
	}
	if err := f.Sync(); err != nil { // else a power cut can leave an empty file that reads as "no gaps" and is never redone
		f.Close()
		return err
	}
	if err := f.Close(); err != nil {
		return err
	}
	if err := os.Chmod(f.Name(), 0o644); err != nil { // CreateTemp makes 0600; the recorder's files are 0644
		return err
	}
	return os.Rename(f.Name(), path)
}

func newerThanAll(out string, inputs ...string) bool {
	o, err := os.Stat(out)
	if err != nil {
		return false
	}
	for _, in := range inputs {
		if s, err := os.Stat(in); err == nil && s.ModTime().After(o.ModTime()) {
			return false
		}
	}
	return true
}

// FillBookGaps writes book_hybrid/<stream>/<day>.jsonl.gz under dir for every stream in book/ and every finished
// UTC day in [from, to] (YYYY-MM-DD, inclusive, empty = open) that has trades. A day whose output is newer than all
// its inputs is skipped, so the nightly rescan only redoes days whose trades or books changed. It returns the
// estimated rows written per stream.
func FillBookGaps(dir, from, to string, now time.Time) (map[string]int, error) {
	streams, err := os.ReadDir(filepath.Join(dir, "book"))
	if err != nil {
		return nil, err
	}
	today := now.UTC().Format("2006-01-02")
	written := map[string]int{}
	for _, st := range streams {
		if !st.IsDir() {
			continue
		}
		s := st.Name()
		days := map[string]bool{}
		for _, sub := range []string{"ticks", "ticks_backfill"} {
			files, _ := filepath.Glob(filepath.Join(dir, sub, s, "*.jsonl.gz"))
			for _, f := range files {
				d := strings.TrimSuffix(filepath.Base(f), ".jsonl.gz")
				if d < today && (from == "" || d >= from) && (to == "" || d <= to) {
					days[d] = true
				}
			}
		}
		for d := range days {
			day, err := time.Parse("2006-01-02", d)
			if err != nil {
				continue
			}
			prevBook := filepath.Join(dir, "book", s, day.AddDate(0, 0, -1).Format("2006-01-02")+".jsonl.gz")
			book := filepath.Join(dir, "book", s, d+".jsonl.gz")
			tk, bf := filepath.Join(dir, "ticks", s, d+".jsonl.gz"), filepath.Join(dir, "ticks_backfill", s, d+".jsonl.gz")
			out := filepath.Join(dir, "book_hybrid", s, d+".jsonl.gz")
			if newerThanAll(out, prevBook, book, tk, bf) {
				continue
			}
			if _, err := os.Stat(prevBook); err != nil {
				continue // no real books the day before: nothing to measure the book's shape on
			}
			prof, err := profileFromBooks(prevBook)
			if err != nil {
				return written, fmt.Errorf("%s: %w", prevBook, err)
			}
			if prof.Rows < hybridMinCal {
				continue
			}
			ts, err := bookTimes(book)
			if err != nil {
				return written, fmt.Errorf("%s: %w", book, err)
			}
			dayEnd := day.AddDate(0, 0, 1).UnixMilli()
			held, err := bookRowsAt(book, gapStarts(ts, dayEnd))
			if err != nil {
				return written, fmt.Errorf("%s: %w", book, err)
			}
			trades, err := readTrades(tk, bf)
			if err != nil {
				return written, fmt.Errorf("%s trades: %w", d, err)
			}
			rows := estimateGapBooks(prof, ts, held, trades, day.UnixMilli(), dayEnd)
			if err := writeGzRows(out, rows); err != nil { // an empty file records "checked, nothing missing"
				return written, err
			}
			written[s] += len(rows)
		}
	}
	return written, nil
}
