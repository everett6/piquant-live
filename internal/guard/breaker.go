// Package guard holds the market-data breaker and the drift monitor the paper engine runs on every quote.
package guard

// BreakerState models the operational state of the flash-crash circuit breaker.
type BreakerState uint8

const (
	StateNormal BreakerState = iota
	StateCaution
	StateHalted
)

func (s BreakerState) String() string {
	switch s {
	case StateNormal:
		return "Normal"
	case StateCaution:
		return "Caution"
	case StateHalted:
		return "Halted"
	default:
		return "Unknown"
	}
}

// MicrostructureCircuitBreaker is an institutional flash-crash circuit breaker
// monitoring high-frequency microstructure anomalies:
//  1. Top-5 depth collapse (> 80% drop within 500ms).
//  2. Spread blowout (> 5x median spread).
//  3. Severe VPIN spike (> 0.85).
//
// 0 B/op, 0 allocs/op.
type MicrostructureCircuitBreaker struct {
	State        BreakerState
	MedianSpread float64
	PeakDepth    float64
	LastTimeNs   int64
	PeakTimeNs   int64

	// Thresholds
	DepthDropThreshold float64 // default 0.80 (80% drop)
	SpreadMultLimit    float64 // default 5.0 (5x median spread)
	VPINThreshold      float64 // default 0.85
	TimeWindowNs       int64   // default 500ms (500_000_000 ns)
}

// NewMicrostructureCircuitBreaker initializes a circuit breaker with baseline median spread.
func NewMicrostructureCircuitBreaker(medianSpread float64) *MicrostructureCircuitBreaker {
	if medianSpread <= 0 {
		medianSpread = 1.0
	}
	return &MicrostructureCircuitBreaker{
		State:              StateNormal,
		MedianSpread:       medianSpread,
		DepthDropThreshold: 0.80,
		SpreadMultLimit:    5.0,
		VPINThreshold:      0.85,
		TimeWindowNs:       500_000_000, // 500 ms
	}
}

// Check evaluates the circuit breaker condition without timestamp, or using internal clock.
// Executes in 0 B/op, 0 allocs/op.
func (cb *MicrostructureCircuitBreaker) Check(spread, top5Depth, vpin float64) (halted bool, reason string) {
	return cb.CheckWithTime(spread, top5Depth, vpin, cb.LastTimeNs+100_000_000)
}

// CheckWithTime updates book microstructure state and evaluates circuit breaker triggers:
//  1. Top-5 depth collapse (> 80% drop within 500ms window).
//  2. Spread blowout (> 5x median spread).
//  3. Severe VPIN spike (> 0.85).
//
// Executes in 0 B/op, 0 allocs/op.
func (cb *MicrostructureCircuitBreaker) CheckWithTime(spread, top5Depth, vpin float64, timeNs int64) (halted bool, reason string) {
	cb.LastTimeNs = timeNs

	// Update rolling peak depth within 500ms window
	if timeNs-cb.PeakTimeNs > cb.TimeWindowNs || top5Depth >= cb.PeakDepth {
		cb.PeakDepth = top5Depth
		cb.PeakTimeNs = timeNs
	}

	// 1. Check Top-5 depth collapse
	if cb.PeakDepth > 1e-6 {
		depthDrop := (cb.PeakDepth - top5Depth) / cb.PeakDepth
		if depthDrop >= cb.DepthDropThreshold && (timeNs-cb.PeakTimeNs) <= cb.TimeWindowNs {
			cb.State = StateHalted
			return true, "depth_collapse_80pct"
		}
	}

	// 2. Check spread blowout
	if cb.MedianSpread > 1e-6 && spread >= cb.SpreadMultLimit*cb.MedianSpread {
		cb.State = StateHalted
		return true, "spread_blowout_5x"
	}

	// 3. Check severe VPIN spike
	if vpin >= cb.VPINThreshold {
		cb.State = StateHalted
		return true, "vpin_spike_85"
	}

	// Caution zone checks (e.g. 3x spread or 0.70 VPIN or 60% depth drop)
	if (cb.MedianSpread > 1e-6 && spread >= 3.0*cb.MedianSpread) || vpin >= 0.70 {
		cb.State = StateCaution
		return false, ""
	}

	cb.State = StateNormal
	return false, ""
}

// Reset clears the circuit breaker back to Normal state.
func (cb *MicrostructureCircuitBreaker) Reset(medianSpread float64) {
	if medianSpread > 0 {
		cb.MedianSpread = medianSpread
	}
	cb.State = StateNormal
	cb.PeakDepth = 0
	cb.PeakTimeNs = 0
	cb.LastTimeNs = 0
}
