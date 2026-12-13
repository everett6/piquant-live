package collect

import (
	"context"
	"fmt"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"
)

// A window that comes back with exactly 250 headlines (GDELT's cap) must be split until each part fits.
func TestFetchGDELTSplitRefetchesFullWindows(t *testing.T) {
	calls := 0
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		calls++
		s, _ := time.Parse("20060102150405", r.URL.Query().Get("startdatetime"))
		e, _ := time.Parse("20060102150405", r.URL.Query().Get("enddatetime"))
		n := 300 * int(e.Sub(s)/time.Minute) / 180 // 300 headlines spread over 3 h
		if n > gdeltMaxRecords {
			n = gdeltMaxRecords
		}
		arts := make([]string, n)
		for i := range arts {
			arts[i] = fmt.Sprintf(`{"url":"u%d","title":"t","seendate":%q}`, i, s.Format("20060102T150405Z"))
		}
		fmt.Fprintf(w, `{"articles":[%s]}`, strings.Join(arts, ","))
	}))
	defer srv.Close()
	oldBase, oldSpacing := GDELTBase, GDELTSpacing
	GDELTBase, GDELTSpacing = srv.URL, 0
	defer func() { GDELTBase, GDELTSpacing = oldBase, oldSpacing }()

	start := time.Date(2026, 8, 1, 0, 0, 0, 0, time.UTC)
	rows, err := fetchGDELTSplit(context.Background(), srv.Client(), "q", start, start.Add(3*time.Hour))
	if err != nil {
		t.Fatal(err)
	}
	if len(rows) != 300 || calls != 3 {
		t.Fatalf("got %d rows in %d calls, want 300 rows in 3 calls (full 3 h, then two 90 min halves)", len(rows), calls)
	}
}
