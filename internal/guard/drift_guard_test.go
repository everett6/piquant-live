package guard

import (
	"math"
	"testing"
)

func TestPageHinkleyDriftGuardDetectionAndRollback(t *testing.T) {
	guard := NewPageHinkleyDriftGuard(0.15, 8.0)

	// 1. Feed 40 stationary low-residual observations
	for i := 0; i < 40; i++ {
		res := 0.30 + 0.05*math.Sin(float64(i)*0.3)
		featNorm := 2.0 + 0.1*math.Cos(float64(i)*0.3)
		detected, stat, thresh := guard.Update(res, featNorm)
		if detected {
			t.Fatalf("unexpected false-alarm drift during stationary warmup at step %d (stat=%v, thresh=%v)", i, stat, thresh)
		}
	}

	// 2. Inject abrupt structural break / residual & feature shift
	var triggered bool
	var peakStat float64
	for i := 0; i < 25; i++ {
		detected, stat, _ := guard.Update(6.5, 9.0)
		if stat > peakStat {
			peakStat = stat
		}
		if detected {
			triggered = true
			break
		}
	}

	if !triggered {
		t.Errorf("expected PageHinkleyDriftGuard to detect structural drift (peakStat=%v)", peakStat)
	}
	st := guard.Status()
	if st.RollbackCount < 1 {
		t.Errorf("expected RollbackCount >= 1 after drift detection, got %d", st.RollbackCount)
	}
}

func BenchmarkPageHinkleyDriftGuardUpdate(b *testing.B) {
	guard := NewPageHinkleyDriftGuard(0.15, 12.0)
	b.ReportAllocs()
	b.ResetTimer()
	var sink float64
	for i := 0; i < b.N; i++ {
		_, stat, thresh := guard.Update(0.45, 2.35)
		sink += stat + thresh
	}
	if math.IsNaN(sink) {
		b.Fatal("NaN")
	}
}
