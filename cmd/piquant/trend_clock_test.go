package main

import (
	"testing"
	"time"

	"piquant-live/internal/collect"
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
}
