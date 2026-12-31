package common

import (
	"math"
	"testing"
)

func TestOnlineHawkesEstimator_CascadeDetection(t *testing.T) {
	// Baseline: mu = 5.0, alpha = 12.0, beta = 20.0 => n = 0.60 (Stable)
	h := NewOnlineHawkesEstimator(5.0, 12.0, 20.0)
	if math.Abs(h.BranchingRatio()-0.60) > 1e-4 {
		t.Fatalf("expected branching ratio 0.60, got %f", h.BranchingRatio())
	}
	if h.IsCascadeRisk() {
		t.Fatalf("expected stable regime, got cascade risk")
	}

	// Trigger cascade: alpha = 18.5, beta = 20.0 => n = 0.925 >= 0.90
	h.SetBranchingRatio(0.925)
	if !h.IsCascadeRisk() {
		t.Fatalf("expected cascade risk when n = 0.925")
	}

	// Reset back to subcritical
	h.SetBranchingRatio(0.60)
	nowNs := int64(1_700_000_000_000_000_000)

	// Simulate trade burst
	for i := 0; i < 10; i++ {
		nowNs += 20_000_000 // 20ms apart
		h.Update(nowNs, i%2 == 0, 1.5)
	}

	lambda := h.Intensity()
	if lambda <= 5.0 {
		t.Fatalf("expected elevated intensity after burst, got %f", lambda)
	}

	// Test decay after 500ms
	laterNs := nowNs + 500_000_000
	decayedLambda := h.IntensityAt(laterNs)
	if decayedLambda >= lambda {
		t.Fatalf("expected decayed intensity %f < %f", decayedLambda, lambda)
	}
}

func TestOnlineHawkesEstimator_ClockMonotonicityAndNaN(t *testing.T) {
	h := NewOnlineHawkesEstimator(5.0, 12.0, 20.0)
	t0 := int64(1_700_000_000_000_000_000)
	h.Update(t0, true, 1.0)

	// Inject out-of-order trade arriving in the past (t0 - 100ms)
	tPast := t0 - 100_000_000
	h.Update(tPast, false, 1.0)

	// Ingest NaN size
	h.Update(t0+50_000_000, true, math.NaN())
	h.Update(t0+100_000_000, false, math.Inf(1))

	intensity := h.Intensity()
	if math.IsNaN(intensity) || math.IsInf(intensity, 0) || intensity <= 0 {
		t.Fatalf("Hawkes intensity poisoned by out-of-order/NaN inputs: %f", intensity)
	}

	imb := h.FlowImbalance()
	if math.IsNaN(imb) || math.IsInf(imb, 0) || imb < -1.0 || imb > 1.0 {
		t.Fatalf("Hawkes FlowImbalance invalid: %f", imb)
	}
}

func BenchmarkOnlineHawkesEstimator_Update(b *testing.B) {
	h := NewOnlineHawkesEstimator(5.0, 12.0, 20.0)
	nowNs := int64(1_700_000_000_000_000_000)

	b.ReportAllocs()
	b.ResetTimer()
	for i := 0; i < b.N; i++ {
		nowNs += 50_000_000
		h.Update(nowNs, (i&1) == 0, 1.0)
	}
}

func BenchmarkOnlineHawkesEstimator_Intensity(b *testing.B) {
	h := NewOnlineHawkesEstimator(5.0, 12.0, 20.0)
	h.Update(1_700_000_000_000_000_000, true, 2.0)

	b.ReportAllocs()
	b.ResetTimer()
	for i := 0; i < b.N; i++ {
		_ = h.Intensity()
	}
}
