package dashboard

import (
	"encoding/json"
	"math"
	"net/http"
	"path/filepath"
	"testing"

	"piquant-live/internal/trend"
)

func TestHandleMarketRegime(t *testing.T) {
	trendDir := filepath.Join(t.TempDir(), "trend")
	srv, err := New(Options{Token: testToken, PeerToken: peerToken, TrendDir: trendDir, DisableLivePing: true})
	if err != nil {
		t.Fatal(err)
	}
	h := srv.Handler()
	auth := map[string]string{"Authorization": "Bearer " + peerToken}
	if rec := get(t, h, http.MethodGet, "/api/market/regime", nil, nil); rec.Code != http.StatusUnauthorized {
		t.Fatalf("expected 401, got %d", rec.Code)
	}
	var body map[string]any
	rec := get(t, h, http.MethodGet, "/api/market/regime", auth, nil)
	if err := json.Unmarshal(rec.Body.Bytes(), &body); err != nil || body["status"] != "uninitialized" {
		t.Fatalf("expected uninitialized, got %d %s", rec.Code, rec.Body.String())
	}

	st := trend.NewState("2026-01-02")
	st.Seed([]trend.Day{{Date: "2026-01-01", Close: 100}, {Date: "2026-01-02", Close: 90}})
	if err := st.Save(filepath.Join(trendDir, "trend_state.json")); err != nil {
		t.Fatal(err)
	}
	var out struct {
		Status string                       `json:"status"`
		Coins  map[string]trend.MarketFacts `json:"coins"`
	}
	rec = get(t, h, http.MethodGet, "/api/market/regime", auth, nil)
	if err := json.Unmarshal(rec.Body.Bytes(), &out); err != nil || out.Status != "ok" {
		t.Fatalf("expected ok, got %d %s", rec.Code, rec.Body.String())
	}
	if b := out.Coins["BTC"]; b.Close != 90 || b.High != 100 || math.Abs(b.FromHighPct+10) > 1e-9 {
		t.Fatalf("unexpected BTC facts: %+v", b)
	}
}
