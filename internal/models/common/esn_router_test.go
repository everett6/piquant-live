package common

import (
	"math"
	"testing"
)

func TestSmartOrderRouterRegimesAndVenues(t *testing.T) {
	sor := NewSmartOrderRouter()

	// 1. Calm regime, shallow queue ahead, moderate alpha, negative perp basis (perp discount -> favorable for buy):
	// Should route passively via MakerPerp
	dMaker := sor.Route(1.20, 0.15, 1.0, 1.0, -1.50)
	if dMaker.Action != RouteMakerPerp {
		t.Errorf("expected RouteMakerPerp for shallow queue and discount perp basis, got %s (theta=%.2f, perp=%.2f)",
			dMaker.Action, dMaker.MakerFraction, dMaker.PerpAllocation)
	}
	if dMaker.MakerFraction != 1.0 || dMaker.TakerFraction != 0.0 {
		t.Errorf("expected MakerFraction=1.0, got %.2f", dMaker.MakerFraction)
	}
	if dMaker.PrimaryVenue != "BINANCE_PERP" {
		t.Errorf("expected BINANCE_PERP primary venue, got %s", dMaker.PrimaryVenue)
	}
	if dMaker.ExpectedEdgeBps <= 0 {
		t.Errorf("expected positive net edge, got %.4f", dMaker.ExpectedEdgeBps)
	}

	// 2. High-urgency alpha with deep queue ahead (low P(fill)) -> should route as Taker or SplitMakerTaker
	dUrgent := sor.Route(18.0, 0.10, 120.0, 1.2, -1.0)
	if dUrgent.Action != RouteTakerPerp && dUrgent.Action != RouteSplitMakerTaker {
		t.Errorf("expected urgent deep-queue order to use TakerPerp or SplitMakerTaker, got %s (theta=%.2f)",
			dUrgent.Action, dUrgent.MakerFraction)
	}
	if dUrgent.TakerFraction <= 0.15 {
		t.Errorf("expected significant TakerFraction > 0.15 on urgent order, got %.2f", dUrgent.TakerFraction)
	}
	if dUrgent.ExpectedSlippageBps <= 0 {
		t.Errorf("expected positive slippage drag when taking liquidity, got %.4f", dUrgent.ExpectedSlippageBps)
	}

	// 3. Interior Maker/Taker split when alpha is medium-high and queue is moderately congested
	dSplit := sor.Route(6.5, 0.25, 28.0, 1.5, 0.0)
	if dSplit.Action != RouteSplitMakerTaker {
		t.Errorf("expected RouteSplitMakerTaker for balanced urgency/queue, got %s (theta=%.2f)",
			dSplit.Action, dSplit.MakerFraction)
	}
	if dSplit.MakerFraction <= 0.15 || dSplit.MakerFraction >= 0.85 {
		t.Errorf("expected interior MakerFraction in (0.15, 0.85), got %.3f", dSplit.MakerFraction)
	}
	if math.Abs((dSplit.MakerFraction+dSplit.TakerFraction)-1.0) > 1e-9 {
		t.Errorf("expected MakerFraction + TakerFraction == 1.0")
	}

	// 4. Strongly adverse perp basis for a buy order (perp trading at steep premium +8 bps) -> shifts toward Spot
	dSpot := sor.Route(1.50, 0.10, 0.8, 1.0, 8.50)
	if dSpot.PrimaryVenue != "BINANCE_SPOT" || dSpot.Action != RouteMakerSpot {
		t.Errorf("expected BINANCE_SPOT / RouteMakerSpot when perp trades at steep premium for buy, got venue=%s action=%s",
			dSpot.PrimaryVenue, dSpot.Action)
	}
}

func BenchmarkSmartOrderRouterRoute(b *testing.B) {
	sor := NewSmartOrderRouter()
	b.ReportAllocs()
	b.ResetTimer()
	var sink float64
	for i := 0; i < b.N; i++ {
		dec := sor.Route(2.45, 0.20, 12.5, 1.65, -0.80)
		sink += dec.ExpectedEdgeBps + dec.MakerFraction
	}
	if math.IsNaN(sink) {
		b.Fatal("NaN")
	}
}
