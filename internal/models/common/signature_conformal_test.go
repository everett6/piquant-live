package common

import (
	"math"
	"testing"
)

func TestSplitConformalCalibratorAndGate(t *testing.T) {
	n := 120
	samples := make([]Sample, n)
	preds := make([]float64, n)
	for i := 0; i < n; i++ {
		vol := 1.0 + float64(i%3)*1.0 // 1.0 (calm), 2.0 (normal), 3.0 (high)
		pred := math.Sin(float64(i)*0.2) * 3.0
		// Residual roughly proportional to vol
		err := (float64((i*7)%11) - 5.0) * 0.25 * vol
		var x [FeatureCount]float64
		x[10] = vol
		samples[i] = Sample{X: x, Y: pred + err, Vol: vol}
		preds[i] = pred
	}

	cal := NewSplitConformalCalibrator(0.10)
	cal.Calibrate(samples, preds)

	if !cal.Calibrated || cal.Quantile <= 0 {
		t.Fatalf("expected calibrated positive quantile, got Calibrated=%v Quantile=%v", cal.Calibrated, cal.Quantile)
	}

	// Verify empirical coverage on calibration set >= 90%
	var covered int
	for i := 0; i < n; i++ {
		lo, hi, cert := cal.Interval(preds[i], samples[i].Vol)
		if lo >= hi {
			t.Fatalf("expected lower < upper, got [%v, %v]", lo, hi)
		}
		if cert < 0 || cert > 1.0 {
			t.Fatalf("expected certitude in [0, 1], got %v", cert)
		}
		if samples[i].Y >= lo-1e-9 && samples[i].Y <= hi+1e-9 {
			covered++
		}
	}
	covRate := float64(covered) / float64(n)
	if covRate < 0.88 {
		t.Errorf("expected empirical 90%% conformal coverage >= 0.88, got %.3f", covRate)
	}

	// Strong forecast should pass conformal gate; tiny forecast should fail
	if !cal.PassesConformalGate(5.5, 1.0, 0.20) {
		t.Errorf("expected strong +5.5 bps forecast in low vol to pass conformal gate")
	}
	if !cal.PassesConformalGate(-5.5, 1.0, 0.20) {
		t.Errorf("expected strong -5.5 bps forecast in low vol to pass conformal gate")
	}
	if cal.PassesConformalGate(0.05, 2.5, 0.30) {
		t.Errorf("expected tiny +0.05 bps forecast in high vol to fail conformal gate")
	}
}

func TestAdaHedgeEnsembleRegretBoundedAdaptation(t *testing.T) {
	ens := NewAdaHedgeEnsemble(6, 0.98)

	// Simulate 80 steps where expert 5 (rough_signature_ofi) is consistently accurate
	// while other experts have larger errors.
	for step := 0; step < 80; step++ {
		target := 2.0 * math.Sin(float64(step)*0.2)
		prevPreds := [MaxEnsembleExperts]float64{
			target + 3.0,  // expert 0: noisy
			-target,       // expert 1: inverted
			0.0,           // expert 2: zero
			target + 2.2,  // expert 3: biased
			target - 2.5,  // expert 4: biased
			target + 0.05, // expert 5: accurate!
		}
		currPreds := prevPreds
		comb, weights := ens.UpdateAndCombine(target, prevPreds, currPreds)
		if !Finite(comb) {
			t.Fatalf("non-finite AdaHedge combined output at step %d: %v", step, comb)
		}
		var sumW float64
		for k := 0; k < 6; k++ {
			sumW += weights[k]
		}
		if math.Abs(sumW-1.0) > 1e-9 {
			t.Fatalf("weights do not sum to 1.0: got %v", sumW)
		}
	}

	// Best expert (index 5) must hold the highest weight
	bestW := ens.Weights[5]
	for k := 0; k < 5; k++ {
		if ens.Weights[k] >= bestW {
			t.Errorf("expected expert 5 weight (%v) > expert %d weight (%v)", bestW, k, ens.Weights[k])
		}
	}
	if bestW < 0.35 {
		t.Errorf("expected AdaHedge to concentrate weight >= 0.35 on best expert, got %v", bestW)
	}
}

func TestAdaHedgeAntiOverfittingUniformMixture(t *testing.T) {
	ens := NewAdaHedgeEnsemble(7, 0.985)

	// Phase 1: 100 ticks where expert 0 dominates
	for step := 0; step < 100; step++ {
		target := 1.5
		prevPreds := [MaxEnsembleExperts]float64{
			1.5,  // expert 0: perfect
			-5.0, // expert 1: wrong
			-5.0, // expert 2: wrong
			-5.0, // expert 3: wrong
			-5.0, // expert 4: wrong
			-5.0, // expert 5: wrong
			-5.0, // expert 6: wrong
		}
		currPreds := prevPreds
		ens.UpdateAndCombine(target, prevPreds, currPreds)
	}

	// Verify that NO expert has starved to 0.0 (anti-overfitting weight floor)
	minW := 0.05 / 7.0 // uniformMixAlpha / K ≈ 0.00714
	for k := 0; k < 7; k++ {
		if ens.Weights[k] < minW*0.95 {
			t.Errorf("expert %d starved to %v, expected floor >= %v", k, ens.Weights[k], minW)
		}
	}

	// Phase 2: Regime flip! Expert 1 suddenly becomes perfect, expert 0 fails
	for step := 0; step < 20; step++ {
		target := -2.0
		prevPreds := [MaxEnsembleExperts]float64{
			10.0, // expert 0: now failing
			-2.0, // expert 1: now perfect
			10.0, 10.0, 10.0, 10.0, 10.0,
		}
		currPreds := prevPreds
		ens.UpdateAndCombine(target, prevPreds, currPreds)
	}

	// Because of anti-overfitting floor, expert 1 should rapidly recover weight without getting stuck
	if ens.Weights[1] <= ens.Weights[0] {
		t.Errorf("expected expert 1 to overtake failing expert 0 after regime flip, got w1=%v w0=%v", ens.Weights[1], ens.Weights[0])
	}
}

func BenchmarkSplitConformalCalibratorInterval(b *testing.B) {
	cal := NewSplitConformalCalibrator(0.10)
	cal.Calibrated = true
	b.ReportAllocs()
	b.ResetTimer()
	var sink float64
	for i := 0; i < b.N; i++ {
		lo, hi, cert := cal.Interval(1.85, 1.40)
		if cal.PassesConformalGate(1.85, 1.40, 0.20) {
			sink += hi - lo + cert
		}
	}
	if math.IsNaN(sink) {
		b.Fatal("NaN")
	}
}

func BenchmarkAdaHedgeEnsembleCombine(b *testing.B) {
	ens := NewAdaHedgeEnsemble(8, 0.985)
	prev := [MaxEnsembleExperts]float64{0.5, 0.4, 0.6, 0.3, 0.55, 0.48, 0.52, 0.45}
	curr := [MaxEnsembleExperts]float64{0.6, 0.5, 0.7, 0.4, 0.65, 0.58, 0.62, 0.55}

	b.Run("Combine", func(b *testing.B) {
		b.ReportAllocs()
		var sink float64
		for i := 0; i < b.N; i++ {
			sink += ens.Combine(&curr)
		}
		if math.IsNaN(sink) {
			b.Fatal("NaN")
		}
	})

	b.Run("UpdateAndCombine", func(b *testing.B) {
		b.ReportAllocs()
		var sink float64
		for i := 0; i < b.N; i++ {
			c, w := ens.UpdateAndCombine(0.55, prev, curr)
			sink += c + w[0]
		}
		if math.IsNaN(sink) {
			b.Fatal("NaN")
		}
	})
}
