package common

import (
	"math"
	"math/rand"
	"testing"
)

// refCombine and refUpdateAndCombine are today's code (copied 2026-12-12). The evolved block must give the same
// float64 bits for every result and every field of the state, for every input, including NaN, Inf, a zero-value
// struct and out-of-range NumExperts or Decay.
// Combine computes the weighted meta-forecast \hat{y}_t = \sum_{k=0}^{K-1} w_{k,t} \hat{y}_{k,t}
// in 0 B/op and 0 allocs/op.
func refCombine(a *AdaHedgeEnsemble, expertPreds *[MaxEnsembleExperts]float64) float64 {
	n := a.NumExperts
	if n <= 0 || n > MaxEnsembleExperts {
		n = MaxEnsembleExperts
	}
	var out float64
	for k := 0; k < n; k++ {
		out += a.Weights[k] * expertPreds[k]
	}
	return out
}

// UpdateAndCombine updates the AdaHedge expert weights from the realized target outcome
// of the previous step (prevActual) and previous expert predictions (prevPreds), updates
// the cumulative mixability gap \Delta_t and adaptive learning rate \eta_t, and returns
// the combined forecast for currPreds along with the updated weight vector in 0 allocs/op.
func refUpdateAndCombine(a *AdaHedgeEnsemble, prevActual float64, prevPreds, currPreds [MaxEnsembleExperts]float64) (combined float64, weights [MaxEnsembleExperts]float64) {
	n := a.NumExperts
	if n <= 0 || n > MaxEnsembleExperts {
		n = MaxEnsembleExperts
	}
	decay := a.Decay
	if decay <= 0 || decay > 1.0 {
		decay = 0.985
	}

	// Ensure weights are initialized if struct was zero-constructed
	var wCheck float64
	for k := 0; k < n; k++ {
		wCheck += a.Weights[k]
	}
	if wCheck <= 1e-12 {
		u := 1.0 / float64(n)
		for k := 0; k < n; k++ {
			a.Weights[k] = u
		}
	}

	// Compute bounded Huber/absolute loss l_{k,t} for each expert and hedge loss h_t = \sum w_k l_k
	var losses [MaxEnsembleExperts]float64
	var hedgeLoss float64
	minLoss := math.MaxFloat64

	for k := 0; k < n; k++ {
		err := math.Abs(prevActual - prevPreds[k])
		// Bounded loss in [0, 25] bps for numerical stability
		if err > 25.0 {
			err = 25.0
		}
		losses[k] = err
		hedgeLoss += a.Weights[k] * err
		if err < minLoss {
			minLoss = err
		}
	}

	eta := a.Eta
	if eta <= 1e-6 || eta > 10.0 {
		eta = math.Log(float64(n)) / math.Max(0.10, a.CumMixGap)
	}

	// Compute mixLoss m_t = -(1/\eta) \ln(\sum_k w_{k,t} \exp(-\eta (l_{k,t} - minLoss))) + minLoss
	var sumExp float64
	for k := 0; k < n; k++ {
		sumExp += a.Weights[k] * math.Exp(-eta*(losses[k]-minLoss))
	}
	mixLoss := minLoss
	if sumExp > 1e-15 {
		mixLoss = minLoss - math.Log(sumExp)/eta
	}

	// Mixability gap \delta_t = \max(0, h_t - m_t)
	deltaGap := hedgeLoss - mixLoss
	if deltaGap < 0 {
		deltaGap = 0
	}
	// Bounded mixability gap prevents learning rate collapse under long-running regime drift
	a.CumMixGap = math.Min(6.0, decay*a.CumMixGap+deltaGap)

	// Adaptive AdaHedge learning rate \eta_{t+1} = \ln(K) / \Delta_t with non-stationary agility floor
	// Floor of 0.15 prevents learning rate freezing (anti-overfitting to past regimes)
	logK := math.Log(float64(n))
	a.Eta = math.Max(0.15, math.Min(3.0, logK/math.Max(0.05, a.CumMixGap)))

	// Update cumulative losses, regrets, and multiplicative weights
	minCumLoss := math.MaxFloat64
	for k := 0; k < n; k++ {
		a.CumLoss[k] = decay*a.CumLoss[k] + losses[k]
		a.CumRegret[k] = decay*a.CumRegret[k] + (hedgeLoss - losses[k])
		if a.CumLoss[k] < minCumLoss {
			minCumLoss = a.CumLoss[k]
		}
	}

	// Non-stationary deficit clipping (Herbster & Warmuth Tracking the Best Expert):
	// Bounding the cumulative loss gap (CumLoss[k] - minCumLoss <= 4.5 / Eta) prevents past regime anchors
	// from paralyzing the ensemble during sudden market regime flips (anti-overfitting to past history).
	maxDeficit := 4.5 / a.Eta
	for k := 0; k < n; k++ {
		if a.CumLoss[k]-minCumLoss > maxDeficit {
			a.CumLoss[k] = minCumLoss + maxDeficit
		}
	}

	var sumW float64
	for k := 0; k < n; k++ {
		w := math.Exp(-a.Eta * (a.CumLoss[k] - minCumLoss))
		a.Weights[k] = w
		sumW += w
	}
	if sumW > 1e-15 {
		invSum := 1.0 / sumW
		for k := 0; k < n; k++ {
			a.Weights[k] *= invSum
		}
	} else {
		u := 1.0 / float64(n)
		for k := 0; k < n; k++ {
			a.Weights[k] = u
		}
	}

	// Anti-overfitting entropy regularization (Laplace / uniform mixture floor):
	// Blends 5% uniform baseline weight to prevent weight starvation and single-expert path overfitting,
	// ensuring all models maintain an exploration floor during sudden volatility regime switches.
	const uniformMixAlpha = 0.05
	u := 1.0 / float64(n)
	for k := 0; k < n; k++ {
		a.Weights[k] = (1.0-uniformMixAlpha)*a.Weights[k] + uniformMixAlpha*u
	}

	a.Steps++
	for k := 0; k < n; k++ {
		combined += a.Weights[k] * currPreds[k]
	}
	return combined, a.Weights
}

func same(x, y float64) bool {
	return math.Float64bits(x) == math.Float64bits(y) || (math.IsNaN(x) && math.IsNaN(y))
}

func sameState(a, b *AdaHedgeEnsemble) bool {
	if a.NumExperts != b.NumExperts || a.Steps != b.Steps || !same(a.Decay, b.Decay) || !same(a.CumMixGap, b.CumMixGap) || !same(a.Eta, b.Eta) {
		return false
	}
	for k := range a.Weights {
		if !same(a.CumLoss[k], b.CumLoss[k]) || !same(a.CumRegret[k], b.CumRegret[k]) || !same(a.Weights[k], b.Weights[k]) {
			return false
		}
	}
	return true
}

var specials = []float64{0, math.Copysign(0, -1), 1e-300, -1e-300, 25, 25.000000001, -25, 1e300, -1e300,
	math.Inf(1), math.Inf(-1), math.NaN(), 1e-15, 0.5, 6, 0.05, 0.15, 3, 10, 1e-6}

func pick(r *rand.Rand) float64 {
	switch r.Intn(10) {
	case 0:
		return specials[r.Intn(len(specials))]
	case 1:
		return r.NormFloat64() * 100
	default:
		return r.NormFloat64() * 3
	}
}

// newPair returns two identical ensembles: fresh, zero-value, odd settings or garbage state.
func newPair(r *rand.Rand) (*AdaHedgeEnsemble, *AdaHedgeEnsemble) {
	var a AdaHedgeEnsemble
	switch r.Intn(4) {
	case 0:
		a = *NewAdaHedgeEnsemble(r.Intn(11)-1, []float64{0.985, 1, 0, -1, 1.5, 0.5, r.Float64()}[r.Intn(7)])
	case 1:
	case 2:
		a.NumExperts, a.Decay, a.Eta, a.CumMixGap = r.Intn(12)-2, pick(r), pick(r), pick(r)
	default:
		a = *NewAdaHedgeEnsemble(7, 0.985)
	}
	if r.Intn(5) == 0 {
		for k := range a.Weights {
			a.Weights[k], a.CumLoss[k], a.CumRegret[k] = pick(r), pick(r), pick(r)
		}
	}
	b := a
	return &a, &b
}

// step feeds both ensembles the same input and reports the first difference.
func step(got, want *AdaHedgeEnsemble, actual float64, prev, curr [MaxEnsembleExperts]float64) string {
	gc, gw := got.UpdateAndCombine(actual, prev, curr)
	wc, ww := refUpdateAndCombine(want, actual, prev, curr)
	if !same(gc, wc) {
		return "combined differs"
	}
	for k := range gw {
		if !same(gw[k], ww[k]) {
			return "returned weights differ"
		}
	}
	if !sameState(got, want) {
		return "state differs"
	}
	if !same(got.Combine(&curr), refCombine(want, &curr)) {
		return "Combine differs"
	}
	return ""
}

func randomInput(r *rand.Rand) (float64, [MaxEnsembleExperts]float64, [MaxEnsembleExperts]float64) {
	var prev, curr [MaxEnsembleExperts]float64
	actual := pick(r)
	for k := range prev {
		prev[k], curr[k] = pick(r), pick(r)
	}
	if r.Intn(8) == 0 {
		for k := range prev {
			prev[k] = actual
		}
	}
	return actual, prev, curr
}

func TestEvolvedHedgeMatchesToday(t *testing.T) {
	r := rand.New(rand.NewSource(1212))
	for s := 0; s < 4000; s++ {
		got, want := newPair(r)
		start := *got
		for i := 0; i < 50; i++ {
			actual, prev, curr := randomInput(r)
			if msg := step(got, want, actual, prev, curr); msg != "" {
				t.Fatalf("sequence %d step %d (start %+v, actual %v, prev %v, curr %v): %s", s, i, start, actual, prev, curr, msg)
			}
		}
	}
}

func TestEvolvedHedgeAllocatesNothing(t *testing.T) {
	e := NewAdaHedgeEnsemble(7, 0.985)
	var prev, curr [MaxEnsembleExperts]float64
	if n := testing.AllocsPerRun(1000, func() {
		prev[0] += 0.1
		c, _ := e.UpdateAndCombine(1.5, prev, curr)
		benchSink += c + e.Combine(&curr)
	}); n != 0 {
		t.Fatalf("%v allocations per call", n)
	}
}

func FuzzEvolvedHedgeMatchesToday(f *testing.F) {
	f.Add(int64(1), 7, 0.985, 0.0, 0.10, 1.5, 0.3)
	f.Add(int64(2), 0, 0.0, 11.0, -1.0, math.Inf(1), math.NaN())
	f.Fuzz(func(t *testing.T, seed int64, n int, decay, eta, gap, actual, p float64) {
		r := rand.New(rand.NewSource(seed))
		got := &AdaHedgeEnsemble{NumExperts: n, Decay: decay, Eta: eta, CumMixGap: gap}
		if seed%3 == 0 {
			got = NewAdaHedgeEnsemble(n, decay)
		}
		want := *got
		var prev, curr [MaxEnsembleExperts]float64
		for k := range prev {
			prev[k], curr[k] = p*float64(k), actual-p
		}
		if msg := step(got, &want, actual, prev, curr); msg != "" {
			t.Fatalf("first step: %s", msg)
		}
		for i := 0; i < 20; i++ {
			a, pv, cu := randomInput(r)
			if msg := step(got, &want, a, pv, cu); msg != "" {
				t.Fatalf("step %d: %s", i, msg)
			}
		}
	})
}

var benchSink float64

// BenchmarkUpdateAndCombine is the score: one call as the engine makes it (7 experts, decay 0.985, bps-sized
// returns and predictions).
func BenchmarkUpdateAndCombine(b *testing.B) {
	r := rand.New(rand.NewSource(7))
	const steps = 1024
	acts := make([]float64, steps)
	preds := make([][MaxEnsembleExperts]float64, steps)
	for i := range acts {
		acts[i] = r.NormFloat64() * 3
		for k := 0; k < 7; k++ {
			preds[i][k] = 0.3*acts[i] + r.NormFloat64()*2
		}
	}
	e := NewAdaHedgeEnsemble(7, 0.985)
	b.ResetTimer()
	for i := 0; i < b.N; i++ {
		j := i & (steps - 1)
		c, _ := e.UpdateAndCombine(acts[j], preds[(j-1)&(steps-1)], preds[j])
		benchSink += c
	}
}
