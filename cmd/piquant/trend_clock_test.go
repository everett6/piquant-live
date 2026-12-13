package main

import (
	"encoding/json"
	"os"
	"path/filepath"
	"testing"
	"time"

	"piquant-live/internal/collect"
	"piquant-live/internal/macro"
)

// A Pi clock 15 h fast must not close the exchange's still-open candle.
func TestFastClockDoesNotCloseTheOpenCandle(t *testing.T) {
	d0 := time.Date(2026, 12, 12, 0, 0, 0, 0, time.UTC).Unix()
	rows := []collect.CandleRow{{T: d0, Close: 1}, {T: d0 + 86400, Close: 90000}} // 12-13 still trading
	fast := time.Date(2026, 12, 14, 1, 0, 0, 0, time.UTC)
	pre, post := splitDays(rows, fast)
	for _, d := range append(pre, post...) {
		if d.Date == "2026-12-13" {
			t.Fatal("open daily candle saved as closed")
		}
	}
	g := []collect.CandleRow{{T: d0}, {T: d0 + 6*3600}}
	if bars := gridBars(g, fast); len(bars) != 1 || bars[0].T != d0 {
		t.Fatalf("open 6h candle saved as closed: %v", bars)
	}
	// correct clock: the finished day is kept once the next candle exists
	pre, post = splitDays(rows, time.Date(2026, 12, 13, 1, 0, 0, 0, time.UTC))
	if all := append(pre, post...); len(all) != 1 || all[0].Date != "2026-12-12" {
		t.Fatalf("finished day not kept: %+v", all)
	}
}

// Cached headlines dated >5m in our future (Pi clock jumped back) must not score the grid;
// headlines within the skew window and in the past still do.
func TestNewsMarksDropsFutureDatedHeadlines(t *testing.T) {
	dir := t.TempDir()
	macroDir := filepath.Join(dir, "macro")
	if err := os.MkdirAll(macroDir, 0o755); err != nil {
		t.Fatal(err)
	}
	now := time.Date(2026, 12, 13, 12, 0, 0, 0, time.UTC)
	mk := func(id string, ts time.Time, score float64) macro.NewsItem {
		return macro.NewsItem{ID: id, Timestamp: ts, Title: id, SentimentScore: score}
	}
	items := []macro.NewsItem{
		mk("past", now.Add(-time.Hour), 0.5),
		mk("skew-ok", now.Add(4*time.Minute), 0.25),
		mk("future", now.Add(2*time.Hour), 1.0),
	}
	raw, err := json.Marshal(items)
	if err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(macroDir, "news_cache.json"), raw, 0o644); err != nil {
		t.Fatal(err)
	}
	marks := newsMarksAt(dir, now)
	if len(marks) != 2 {
		t.Fatalf("marks = %+v, want past + within-skew only", marks)
	}
	for _, m := range marks {
		if m.Score == 1.0 {
			t.Fatalf("future-dated headline scored the grid: %+v", marks)
		}
	}
}
