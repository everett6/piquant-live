package collect

import (
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"piquant-live/internal/durable"
	"strings"
	"sync/atomic"
	"testing"
	"time"
	"unicode/utf8"
)

func readAll(t *testing.T, path string) []string {
	t.Helper()
	var lines []string
	if err := ReadRows(path, func(b []byte) error { lines = append(lines, string(b)); return nil }); err != nil {
		t.Fatalf("ReadRows: %v", err)
	}
	return lines
}

func TestDailyStore_AppendsMembersAndToleratesTruncation(t *testing.T) {
	dir := t.TempDir()
	s, err := newDailyStore(dir)
	if err != nil {
		t.Fatal(err)
	}
	day := time.Date(2026, 11, 10, 12, 0, 0, 0, time.UTC)
	for i := 0; i < 3; i++ {
		_ = s.Add(day, map[string]int{"i": i})
		if err := s.Flush(); err != nil { // one gzip member per flush
			t.Fatal(err)
		}
	}
	_ = s.Add(day.Add(24*time.Hour), map[string]int{"i": 99})
	_ = s.Flush()
	path := filepath.Join(dir, "2026-11-10.jsonl.gz")
	if got := readAll(t, path); len(got) != 3 || got[2] != `{"i":2}` {
		t.Fatalf("got %v", got)
	}
	if s.Total() != 4 {
		t.Fatalf("total %d", s.Total())
	}
	// Simulate a crash mid-write: append a partial gzip member.
	f, _ := os.OpenFile(path, os.O_APPEND|os.O_WRONLY, 0o644)
	_, _ = f.Write([]byte{0x1f, 0x8b, 0x08, 0x00})
	f.Close()
	if got := readAll(t, path); len(got) != 3 {
		t.Fatalf("expected earlier rows to survive truncation, got %v", got)
	}
}

const sampleRSS = `<?xml version="1.0"?><rss><channel><title>Feed</title>
<item><title>Bitcoin &amp; ETFs rally</title><link>https://x.test/a</link><pubDate>Mon, 10 Nov 2026 10:00:00 GMT</pubDate><description>&lt;p&gt;Flows up&lt;/p&gt;</description></item>
<item><title>Fed holds rates</title><link>https://x.test/b</link></item>
</channel></rss>`

func TestParseRSSAndDedup(t *testing.T) {
	now := time.Date(2026, 11, 10, 12, 0, 0, 0, time.UTC)
	rows, err := parseRSS([]byte(sampleRSS), "https://x.test/rss", now)
	if err != nil || len(rows) != 2 {
		t.Fatalf("rows=%v err=%v", rows, err)
	}
	if rows[0].Title != "Bitcoin & ETFs rally" || strings.Contains(rows[0].Summary, "<p>") {
		t.Fatalf("unexpected cleaning: %+v", rows[0])
	}
	if rows[0].PublishedAt.IsZero() || rows[0].ID == rows[1].ID {
		t.Fatalf("bad time/id: %+v", rows)
	}
	tr := newNewsTracker(t.TempDir())
	if !tr.fresh(rows[0].ID, now) || tr.fresh(rows[0].ID, now) {
		t.Fatal("tracker should accept once then reject duplicates")
	}
}

func TestBackfillCoinbaseCandles_WritesDaysAndResumes(t *testing.T) {
	var calls atomic.Int32
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		calls.Add(1)
		start, _ := time.Parse(time.RFC3339, r.URL.Query().Get("start"))
		// newest first, like Coinbase
		fmt.Fprintf(w, "[[%d,1,3,2,2.5,10],[%d,1,3,2,2.5,10]]", start.Add(time.Minute).Unix(), start.Unix())
	}))
	defer srv.Close()
	old := CoinbaseCandlesBase
	CoinbaseCandlesBase = srv.URL
	defer func() { CoinbaseCandlesBase = old }()

	dir := t.TempDir()
	to := time.Date(2026, 11, 10, 0, 0, 0, 0, time.UTC)
	from := to.Add(-48 * time.Hour)
	if err := BackfillCoinbaseCandles(context.Background(), srv.Client(), dir, "BTC-USD", from, to, nil); err != nil {
		t.Fatal(err)
	}
	first := calls.Load()
	if first != 10 { // 2 days x ceil(1440/300)=5 requests
		t.Fatalf("expected 10 requests, got %d", first)
	}
	lines := readAll(t, filepath.Join(dir, "candles", "BTC-USD", "2026-11-09.jsonl.gz"))
	if len(lines) != 10 {
		t.Fatalf("expected 10 candles, got %d", len(lines))
	}
	var a, b CandleRow
	_ = json.Unmarshal([]byte(lines[0]), &a)
	_ = json.Unmarshal([]byte(lines[1]), &b)
	if a.T >= b.T || a.Open != 2 || a.Low != 1 || a.High != 3 || a.Close != 2.5 {
		t.Fatalf("candles not sorted/parsed: %+v %+v", a, b)
	}
	if err := BackfillCoinbaseCandles(context.Background(), srv.Client(), dir, "BTC-USD", from, to, nil); err != nil {
		t.Fatal(err)
	}
	if calls.Load() != first {
		t.Fatal("completed days must not be refetched")
	}
}

func TestBackfillGDELT_RetriesThrottleAndResumes(t *testing.T) {
	var calls atomic.Int32
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if calls.Add(1) == 1 {
			fmt.Fprint(w, "Please limit requests to one every 5 seconds")
			return
		}
		fmt.Fprint(w, `{"articles":[{"url":"https://n.test/1","title":"Bitcoin hits high","seendate":"20261109T120000Z","domain":"n.test","language":"English","sourcecountry":"US"}]}`)
	}))
	defer srv.Close()
	oldBase, oldSpace, oldRetry := GDELTBase, GDELTSpacing, GDELTRetryBase
	GDELTBase, GDELTSpacing, GDELTRetryBase = srv.URL, time.Millisecond, time.Millisecond
	defer func() { GDELTBase, GDELTSpacing, GDELTRetryBase = oldBase, oldSpace, oldRetry }()

	dir := t.TempDir()
	to := time.Date(2026, 11, 10, 0, 0, 0, 0, time.UTC)
	from := to.Add(-6 * time.Hour)
	ctx, cancel := context.WithTimeout(context.Background(), 40*time.Second)
	defer cancel()
	if err := BackfillGDELT(ctx, srv.Client(), dir, "crypto", "bitcoin", from, to, 3*time.Hour, nil); err != nil {
		t.Fatal(err)
	}
	n := calls.Load()
	if n != 3 { // 1 throttled + 2 windows
		t.Fatalf("expected 3 calls, got %d", n)
	}
	lines := readAll(t, filepath.Join(dir, "gdelt", "crypto", "2026-11-09.jsonl.gz"))
	if len(lines) != 2 || !strings.Contains(lines[0], `"query":"crypto"`) {
		t.Fatalf("unexpected rows %v", lines)
	}
	if err := BackfillGDELT(ctx, srv.Client(), dir, "crypto", "bitcoin", from, to, 3*time.Hour, nil); err != nil {
		t.Fatal(err)
	}
	if calls.Load() != n {
		t.Fatal("completed windows must not be refetched")
	}
	// A power cut that tears progress.json falls back to the backup copy, not to "nothing done".
	prog := filepath.Join(dir, "gdelt", "crypto", "progress.json")
	if err := os.WriteFile(prog, []byte("{"), 0o644); err != nil {
		t.Fatal(err)
	}
	if err := BackfillGDELT(ctx, srv.Client(), dir, "crypto", "bitcoin", from, to, 3*time.Hour, nil); err != nil {
		t.Fatal(err)
	}
	if calls.Load() > n+1 {
		t.Fatalf("torn progress refetched every window: %d calls", calls.Load()-n)
	}
	_ = os.WriteFile(prog, []byte("{"), 0o644)
	_ = os.WriteFile(durable.BackupPath(prog), []byte("{"), 0o644)
	if err := BackfillGDELT(ctx, srv.Client(), dir, "crypto", "bitcoin", from, to, 3*time.Hour, nil); err == nil {
		t.Fatal("a damaged progress file with no good backup must stop the backfill")
	}
}

func TestBackfillGDELT_NoSleepOnFinalAttempt(t *testing.T) {
	var calls atomic.Int32
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		calls.Add(1)
		fmt.Fprint(w, "Please limit requests to one every 5 seconds")
	}))
	defer srv.Close()
	oldBase, oldRetry := GDELTBase, GDELTRetryBase
	GDELTBase, GDELTRetryBase = srv.URL, 40*time.Millisecond
	defer func() { GDELTBase, GDELTRetryBase = oldBase, oldRetry }()

	start := time.Now()
	_, err := fetchGDELTWindow(context.Background(), srv.Client(), "bitcoin",
		time.Date(2026, 11, 10, 0, 0, 0, 0, time.UTC),
		time.Date(2026, 11, 10, 3, 0, 0, 0, time.UTC))
	elapsed := time.Since(start)
	if err == nil {
		t.Fatal("expected error when all attempts are throttled")
	}
	if calls.Load() != 4 {
		t.Fatalf("calls = %d, want 4", calls.Load())
	}
	// Attempts 0,1,2 sleep 40+80+120 = 240ms; attempt 3 (final) must not sleep (+160ms).
	if elapsed >= 380*time.Millisecond {
		t.Fatalf("elapsed %v suggests final attempt slept unnecessarily", elapsed)
	}
}

func TestBackfillGDELT_AbortsAfterConsecFailures(t *testing.T) {
	var calls atomic.Int32
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		calls.Add(1)
		w.WriteHeader(http.StatusServiceUnavailable)
	}))
	defer srv.Close()
	oldBase, oldSpace, oldRetry, oldMax := GDELTBase, GDELTSpacing, GDELTRetryBase, GDELTMaxConsecFailures
	GDELTBase, GDELTSpacing, GDELTRetryBase, GDELTMaxConsecFailures = srv.URL, time.Millisecond, time.Millisecond, 2
	defer func() {
		GDELTBase, GDELTSpacing, GDELTRetryBase, GDELTMaxConsecFailures = oldBase, oldSpace, oldRetry, oldMax
	}()

	to := time.Date(2026, 11, 10, 0, 0, 0, 0, time.UTC)
	from := to.Add(-15 * time.Hour) // 5 windows of 3h
	err := BackfillGDELT(context.Background(), srv.Client(), t.TempDir(), "crypto", "bitcoin", from, to, 3*time.Hour, nil)
	if err == nil || !strings.Contains(err.Error(), "2 consecutive failed windows") {
		t.Fatalf("expected consecutive failure abort, got err=%v", err)
	}
	// 2 windows x 4 attempts = 8 calls (not 5 x 4 = 20).
	if calls.Load() != 8 {
		t.Fatalf("calls = %d, want 8", calls.Load())
	}
}

func TestHTTPGetRetriesARefusedFeedWithTheOtherUserAgent(t *testing.T) {
	var hits atomic.Int32
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		hits.Add(1)
		if strings.Contains(r.UserAgent(), "Mozilla") { // what CoinDesk did on 2026-12-12
			w.WriteHeader(http.StatusTooManyRequests)
			return
		}
		_, _ = w.Write([]byte("<rss/>"))
	}))
	defer srv.Close()
	body, code, err := httpGet(context.Background(), srv.Client(), srv.URL, 1<<10)
	if err != nil || code != http.StatusOK || string(body) != "<rss/>" || hits.Load() != 2 {
		t.Fatalf("got %q %d %v after %d requests", body, code, err, hits.Load())
	}
	hits.Store(0)
	srv.Config.Handler = http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		hits.Add(1)
		w.WriteHeader(http.StatusNotFound) // not a refusal: no second request
	})
	if _, code, _ = httpGet(context.Background(), srv.Client(), srv.URL, 1<<10); code != http.StatusNotFound || hits.Load() != 1 {
		t.Fatalf("404: code %d after %d requests", code, hits.Load())
	}
}

// Fed/SEC feeds keep items listed for weeks; once the tracker forgets one it must not be saved again as new.
func TestPollNewsSkipsHeadlinesOlderThanTheTrackerRemembers(t *testing.T) {
	old := time.Now().UTC().Add(-10 * 24 * time.Hour).Format(time.RFC1123)
	recent := time.Now().UTC().Add(-time.Hour).Format(time.RFC1123)
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		fmt.Fprintf(w, `<rss><channel><item><title>FOMC statement</title><link>https://x.test/old</link><pubDate>%s</pubDate></item>`+
			`<item><title>Fresh</title><link>https://x.test/new</link><pubDate>%s</pubDate></item></channel></rss>`, old, recent)
	}))
	defer srv.Close()
	dir := t.TempDir()
	c, err := New(Config{Dir: dir, Feeds: []string{srv.URL}}, nil, nil, nil)
	if err != nil {
		t.Fatal(err)
	}
	c.pollNews(context.Background(), newNewsTracker(filepath.Join(dir, "news")))
	if err := c.news.Flush(); err != nil {
		t.Fatal(err)
	}
	var titles []string
	files, _ := filepath.Glob(filepath.Join(dir, "news", "*.jsonl.gz"))
	for _, f := range files {
		_ = ReadRows(f, func(line []byte) error {
			var r NewsRow
			_ = json.Unmarshal(line, &r)
			titles = append(titles, r.Title)
			return nil
		})
	}
	if len(titles) != 1 || titles[0] != "Fresh" {
		t.Fatalf("saved %v, want only the fresh headline", titles)
	}
	if got := cleanText(strings.Repeat("€", 300), 400); !utf8.ValidString(got) || len(got) > 400 {
		t.Fatalf("cut inside a character: %q", got[len(got)-3:])
	}
}
