// OpenEvolve target: the execution path's per-event decision math. The Pi's paper engine calls
// AdaHedgeEnsemble.UpdateAndCombine twice per market event inside evaluateQuotesAndGating (17% of that function's
// time on 2026-12-12; 7 experts, decay 0.985). Only the EVOLVE-BLOCK is used; evaluator.py splices it into a temp
// copy of internal/models/common/meta_hedge.go. It may use only the math package.

package common

// EVOLVE-BLOCK-START
// Combine computes the weighted meta-forecast \hat{y}_t = \sum_{k=0}^{K-1} w_{k,t} \hat{y}_{k,t}
// in 0 B/op and 0 allocs/op.
func (a *AdaHedgeEnsemble) Combine(expertPreds *[MaxEnsembleExperts]float64) float64 {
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
func (a *AdaHedgeEnsemble) UpdateAndCombine(prevActual float64, prevPreds, currPreds [MaxEnsembleExperts]float64) (combined float64, weights [MaxEnsembleExperts]float64) {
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
// EVOLVE-BLOCK-END
