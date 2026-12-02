package trend

import (
	_ "embed"
	"encoding/json"
	"math"
)

// RegimeNote explains the label shown by `piquant regime` and /api/market/regime (PREREG73, PREREG74).
const RegimeNote = "Label = the 20% rule (BEAR after a 20% fall from the high, BULL after a 20% rise from the low), shown " +
	"by owner choice; it missed PREREG73's 85% bar. Past numbers are frequencies on daily closes 2016-2025, not forecasts. " +
	"\"In a correction\" (\"in a rally\") means the close is past halfway to the next turn: 10.6% below the high (9.5% " +
	"above the low) since the last turn. It is not a turn: in PREREG75 this mark changed side about every 11 days on BTC, " +
	"and 270 of 299 changes were undone within 30 days."

//go:embed regime_record.json
var regimeRecordJSON []byte // written by research/quant_lab/run_round74.py

// HorizonStat is what followed a label in the past, H days later.
type HorizonStat struct {
	H    int     `json:"h"`    // days ahead
	Up   float64 `json:"up"`   // share of days the close H days later was higher
	Same float64 `json:"same"` // share of days the label was unchanged H days later
	Days int     `json:"days"` // days counted
}

// Record is a coin's measured track record for the 20% rule (daily closes to 2025-06-30).
type Record struct {
	Agreement      float64                  `json:"agreement"`        // share of days matching hindsight bull/bear periods
	LagMedianDays  float64                  `json:"lag_median_days"`  // median delay after the real top or bottom
	FalseFlips30d  int                      `json:"false_flips_30d"`  // flips undone within 30 days
	Flips          int                      `json:"flips"`            // flips in the scored period
	Warmup300Match float64                  `json:"warmup_300_match"` // label from 300 closes equals the full-history label
	After          map[string][]HorizonStat `json:"after"`            // by label: BULL, BEAR
}

var regimeRecords = func() map[string]Record {
	var r struct {
		Coins map[string]Record `json:"coins"`
	}
	if err := json.Unmarshal(regimeRecordJSON, &r); err != nil {
		panic("trend: bad regime_record.json: " + err.Error())
	}
	return r.Coins
}()

// Label is the 20% rule's state on the last close.
type Label struct {
	State  string  `json:"state"`             // BULL, BEAR, or "" (no confirmed 20% move yet, or too few closes)
	Since  string  `json:"since,omitempty"`   // day the 20% move was confirmed
	FlipAt float64 `json:"flip_at,omitempty"` // close that would flip the label
	// SubPhase is "correction" (BULL, close below sqrt(0.8) x the high since the turn) or "rally" (BEAR, close above
	// sqrt(1.2) x the low), as research/quant_lab/run_round75.halfway; "" otherwise. A fact, not a turn (PREREG75 FAIL).
	SubPhase string  `json:"sub_phase,omitempty"`
	Record   *Record `json:"record,omitempty"` // nil when not measured for this coin
}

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
	Label       Label   `json:"label"`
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

// TwentyPct runs the online +/-20% rule over h exactly as research/quant_lab/run_round73.twenty_pct does (PREREG73 D2):
// BEAR once a close is 20% below the highest close since the last BULL turn, BULL once 20% above the lowest since BEAR.
func TwentyPct(h []Day) Label {
	const bull, bear = 1, -1
	var l Label
	phase, hi, lo := 0, 0, 0
	for t, d := range h {
		c := d.Close
		if phase != bear && c > h[hi].Close {
			hi = t
		}
		if phase != bull && c < h[lo].Close {
			lo = t
		}
		if phase != bear && c <= 0.8*h[hi].Close {
			phase, l.Since, lo = bear, d.Date, argExtreme(h, hi, t, -1)
		} else if phase != bull && c >= 1.2*h[lo].Close {
			phase, l.Since, hi = bull, d.Date, argExtreme(h, lo, t, 1)
		}
	}
	switch phase {
	case bull:
		l.State, l.FlipAt = "BULL", 0.8*h[hi].Close
		if h[len(h)-1].Close < math.Sqrt(0.8)*h[hi].Close {
			l.SubPhase = "correction"
		}
	case bear:
		l.State, l.FlipAt = "BEAR", 1.2*h[lo].Close
		if h[len(h)-1].Close > math.Sqrt(1.2)*h[lo].Close {
			l.SubPhase = "rally"
		}
	}
	return l
}

// argExtreme returns the first index of the highest (sign 1) or lowest (sign -1) close in h[a..b].
func argExtreme(h []Day, a, b, sign int) int {
	best := a
	for i := a + 1; i <= b; i++ {
		if float64(sign)*(h[i].Close-h[best].Close) > 0 {
			best = i
		}
	}
	return best
}

// labelReady: the label from a short history equals the full-history one on 100% of days with 400 closes (PREREG73) and,
// where measured, with 300 (PREREG74). Unmeasured coins wait for 400.
func labelReady(n int, rec *Record) bool {
	return n >= 400 || (rec != nil && rec.Warmup300Match >= 0.99 && n >= 300)
}

// RegimeFacts returns Facts, with the 20% rule label and its record, for each coin that has history in st.
func RegimeFacts(st *State) map[string]MarketFacts {
	out := map[string]MarketFacts{}
	for coin, h := range map[string][]Day{"BTC": st.History, "ETH": st.ETHHistory, "SOL": st.SOLHistory} {
		f, ok := Facts(h)
		if !ok {
			continue
		}
		var rec *Record
		if r, ok := regimeRecords[coin]; ok {
			rec = &r
		}
		if labelReady(len(h), rec) {
			f.Label = TwentyPct(h)
			f.Label.Record = rec
		}
		out[coin] = f
	}
	return out
}
