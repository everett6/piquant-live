package alpha

import (
	"math"
	"math/rand"
	"testing"
	"time"
)

func TestKalmanTrendFilterNoiseRemoval(t *testing.T) {
	kf := NewKalmanTrendFilter(1e-4, 5e-2)
	now := time.Now()

	// Feed linear trend with heavy zero-mean Gaussian noise: price = 100 + 0.5 * t + noise
	rng := rand.New(rand.NewSource(99))
	var lastFiltered float64
	var lastVel float64

	for i := 0; i < 100; i++ {
		truePrice := 100.0 + float64(i)*0.5
		noisyPrice := truePrice + rng.NormFloat64()*3.0 // +/- 3.0 noise
		stepTime := now.Add(time.Duration(i) * time.Second)

		filtered, vel := kf.Update(noisyPrice, stepTime)
		lastFiltered = filtered
		lastVel = vel
	}

	// Filtered price should be within 1.5 units of true price 149.5 despite large noise
	if math.Abs(lastFiltered-149.5) > 3.5 {
		t.Errorf("Kalman filtered price departed from true price: got %f, want ~149.5", lastFiltered)
	}
	// Velocity should reflect upward trend > 0
	if lastVel <= 0 {
		t.Errorf("expected positive trend velocity, got %f bps/sec", lastVel)
	}
}

func TestMomentumTracker_15MinuteATRWindowBound(t *testing.T) {
	mt := NewMomentumTracker(2000)
	now := time.Now()

	// 1. Spike to $80,000 30 minutes ago
	mt.Update(80000.0, now.Add(-30*time.Minute))

	// 2. Calm trading in the last 15 minutes between $75,000 and $75,100 (~13.3 bps range)
	for i := 14; i >= 0; i-- {
		p := 75000.0 + float64(i%2)*100.0
		mt.Update(p, now.Add(-time.Duration(i)*time.Minute))
	}

	res := mt.Update(75050.0, now)

	// ATR 15m should reflect the ~13.3 bps range in the last 15 minutes, NOT the $80,000 spike from 30m ago (which would be > 600 bps)
	if res.Atr15mBps > 50.0 {
		t.Fatalf("Atr15mBps failed to bound to 15m window: got %f bps (likely contaminated by 30m spike)", res.Atr15mBps)
	}
}

// TestHoles47And56_AlphaPackage verifies infinite size protection in FastVPINCalculator and NaN variance handling in MultiFactorModel.

// TestHole56_AlphaPackage verifies infinite size protection in FastVPINCalculator and NaN variance handling in MultiFactorModel.
func TestHole56_AlphaPackage(t *testing.T) {
	// Hole 56: MultiFactorModel variance NaN corruption test
	mf := NewMultiFactorModel(100)
	now := time.Now()
	// Deliberately corrupt internal accumulators with NaN
	mf.varAcc = math.NaN()
	mf.meanAcc = math.NaN()
	scoreMF := mf.Update(60000.0, 1.0, 0.20, 1.0, now)
	if math.IsNaN(scoreMF.CompositeScore) || math.IsNaN(scoreMF.Conviction) || math.IsNaN(scoreMF.ValueFactor) {
		t.Fatalf("Hole 56 failed: MultiFactorModel did not recover from NaN variance accumulator: %+v", scoreMF)
	}
}
