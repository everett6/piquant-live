package trend

// RegimeNote says why `piquant regime` and /api/market/regime show no bull/bear label (PREREG73, 2026-12-01).
const RegimeNote = "No bull/bear label: PREREG73 found no causal detector that matches hindsight bull/bear periods " +
	"well enough (BTC 2016-2025: SMA50/200 cross 58.5%, online 20% rule 71.0% of days; 85% needed)."

// MarketFacts are plain facts about the last close. SMA and vs-SMA fields are 0 when there are too few closes.
type MarketFacts struct {
	Date        string  `json:"date"`
	Close       float64 `json:"close"`
	SMA50       float64 `json:"sma50"`
	SMA200      float64 `json:"sma200"`
	VsSMA50Pct  float64 `json:"vs_sma50_pct"`
	VsSMA200Pct float64 `json:"vs_sma200_pct"`
	Days        int     `json:"days"` // closes the high and low are taken from
	High        float64 `json:"high"`
	HighDate    string  `json:"high_date"`
	FromHighPct float64 `json:"from_high_pct"` // <= 0
	Low         float64 `json:"low"`
	LowDate     string  `json:"low_date"`
	FromLowPct  float64 `json:"from_low_pct"` // >= 0
}

// Facts returns the facts for the last close of h; false when h is empty or its last close is not a price.
func Facts(h []Day) (MarketFacts, bool) {
	if len(h) == 0 || !validPrice(h[len(h)-1].Close) {
		return MarketFacts{}, false
	}
	last := h[len(h)-1]
	f := MarketFacts{Date: last.Date, Close: last.Close, Days: len(h),
		High: last.Close, HighDate: last.Date, Low: last.Close, LowDate: last.Date}
	for _, d := range h {
		if !validPrice(d.Close) {
			continue
		}
		if d.Close > f.High {
			f.High, f.HighDate = d.Close, d.Date
		}
		if d.Close < f.Low {
			f.Low, f.LowDate = d.Close, d.Date
		}
	}
	pct := func(a, b float64) float64 { return (a/b - 1) * 100 }
	f.FromHighPct, f.FromLowPct = pct(f.Close, f.High), pct(f.Close, f.Low)
	if s, ok := sma(h, 50); ok {
		f.SMA50, f.VsSMA50Pct = s, pct(f.Close, s)
	}
	if s, ok := sma(h, 200); ok {
		f.SMA200, f.VsSMA200Pct = s, pct(f.Close, s)
	}
	return f, true
}

// RegimeFacts returns Facts for each coin that has history in st.
func RegimeFacts(st *State) map[string]MarketFacts {
	out := map[string]MarketFacts{}
	for coin, h := range map[string][]Day{"BTC": st.History, "ETH": st.ETHHistory, "SOL": st.SOLHistory} {
		if f, ok := Facts(h); ok {
			out[coin] = f
		}
	}
	return out
}
