package dashboard

import (
	"encoding/json"
	"net/http"
	"os"
	"path/filepath"
	"testing"
	"time"

	"piquant-live/internal/trend"
)

// The Schwab plan for a portfolio that holds SOL (Q51) must include BSOL, not drop the SOL sleeve.
func TestSchwabPlanKeepsSOL(t *testing.T) {
	dir := t.TempDir()
	trendDir, carryDir, dtb3 := filepath.Join(dir, "trend"), filepath.Join(dir, "carry"), filepath.Join(dir, "DTB3.csv")
	srv, err := New(Options{Token: testToken, PeerToken: peerToken, TrendDir: trendDir, CarryDir: carryDir,
		DTB3Path: dtb3, DisableLivePing: true})
	if err != nil {
		t.Fatal(err)
	}
	t0 := time.Date(2026, 1, 1, 0, 0, 0, 0, time.UTC)
	series := func(from, to int, base, step float64) []trend.Day {
		var h []trend.Day
		for i := from; i < to; i++ {
			h = append(h, trend.Day{Date: t0.AddDate(0, 0, i).Format("2006-01-02"), Close: base + step*float64(i)})
		}
		return h
	}
	st := trend.NewState(t0.AddDate(0, 0, 59).Format("2006-01-02"))
	st.Seed(series(0, 60, 100, 1))
	st.SeedETH(series(0, 60, 50, 0.5))
	st.SeedSOL(series(0, 60, 20, 0.2))
	st.Advance(series(60, 70, 100, 1))
	st.AdvanceETH(series(60, 70, 50, 0.5))
	st.AdvanceSOL(series(60, 70, 20, 0.2))
	if err := st.Save(filepath.Join(trendDir, "trend_state.json")); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(dtb3, []byte("date,rate\n2026-03-01,4.0\n"), 0o644); err != nil {
		t.Fatal(err)
	}

	rec := get(t, srv.Handler(), http.MethodGet, "/api/paper/schwab-plan?portfolio=q51&nav=10000",
		map[string]string{"Authorization": "Bearer " + peerToken}, nil)
	var body struct {
		Blend  trend.BlendSummary `json:"blend"`
		Schwab struct {
			Allocations []struct {
				Symbol    string  `json:"symbol"`
				TargetPct float64 `json:"target_pct"`
			} `json:"allocations"`
		} `json:"schwab"`
	}
	if err := json.Unmarshal(rec.Body.Bytes(), &body); err != nil || rec.Code != http.StatusOK {
		t.Fatalf("expected 200, got %d: %s", rec.Code, rec.Body.String())
	}
	if body.Blend.TargetSOLPortPct <= 0 {
		t.Fatalf("test setup: Q51 should hold SOL here: %+v", body.Blend)
	}
	for _, a := range body.Schwab.Allocations {
		if a.Symbol == "BSOL" {
			return
		}
	}
	t.Fatalf("BSOL missing for SOL target %.2f%%: %+v", body.Blend.TargetSOLPortPct, body.Schwab.Allocations)
}
