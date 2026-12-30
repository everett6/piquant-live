package guard

import "testing"

func TestMicrostructureCircuitBreaker(t *testing.T) {
	cb := NewMicrostructureCircuitBreaker(1.0) // median spread = 1.0

	// 1. Normal conditions
	halted, reason := cb.CheckWithTime(1.0, 100.0, 0.2, 100_000_000)
	if halted || cb.State != StateNormal {
		t.Errorf("expected Normal state, got halted=%v, state=%v", halted, cb.State)
	}

	// 2. Spread blowout: spread jumps to 5.5x median spread
	halted, reason = cb.CheckWithTime(5.5, 100.0, 0.2, 200_000_000)
	if !halted || reason != "spread_blowout_5x" || cb.State != StateHalted {
		t.Errorf("expected halted on spread blowout, got halted=%v, reason=%q", halted, reason)
	}

	// Reset
	cb.Reset(1.0)

	// 3. VPIN spike: vpin exceeds 0.85
	halted, reason = cb.CheckWithTime(1.0, 100.0, 0.88, 300_000_000)
	if !halted || reason != "vpin_spike_85" || cb.State != StateHalted {
		t.Errorf("expected halted on VPIN spike, got halted=%v, reason=%q", halted, reason)
	}

	// Reset
	cb.Reset(1.0)

	// 4. Top-5 depth collapse: drops from 100 to 15 (85% drop) within 300ms
	cb.CheckWithTime(1.0, 100.0, 0.2, 400_000_000)
	halted, reason = cb.CheckWithTime(1.0, 15.0, 0.2, 600_000_000)
	if !halted || reason != "depth_collapse_80pct" || cb.State != StateHalted {
		t.Errorf("expected halted on depth collapse, got halted=%v, reason=%q", halted, reason)
	}
}

func BenchmarkMicrostructureCircuitBreaker(b *testing.B) {
	cb := NewMicrostructureCircuitBreaker(1.0)
	b.ReportAllocs()
	b.ResetTimer()
	for i := 0; i < b.N; i++ {
		_, _ = cb.Check(1.2, 95.0, 0.35)
	}
}
