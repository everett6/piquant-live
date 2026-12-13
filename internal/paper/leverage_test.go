package paper

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

func TestDynamicLeverageController_CalmRegime(t *testing.T) {
	cfg := DefaultDynamicLeverageConfig()
	cfg.BaseLeverage, cfg.MaxLeverage = 2.5, 3.5
	ctrl := NewDynamicLeverageController(cfg)

	// In calm regime: vol=15bps, vpin=0.25, hawkes=0.50, dd=0.10%
	st := ctrl.Compute(15.0, 0.25, 0.50, 0.10, false)

	if st.EffectiveLeverage < 2.0 || st.EffectiveLeverage > 3.0 {
		t.Errorf("expected calm leverage ~2.5x, got %.2fx", st.EffectiveLeverage)
	}
	if st.RegimeName != "CALM_MAKER" {
		t.Errorf("expected CALM_MAKER, got %s", st.RegimeName)
	}

	// Compute order size for $1,000 equity on BTC at $65,000
	btcSize := ctrl.ComputeOrderSize(1000.0, st.EffectiveLeverage, 65000.0, 2)
	// Notional should be ~$1,250 -> ~0.0192 BTC
	notional := btcSize * 65000.0
	if notional < 1000.0 || notional > 1500.0 {
		t.Errorf("expected order notional ~$1250, got $%.2f (size=%.4f)", notional, btcSize)
	}
}

func TestDynamicLeverageController_ToxicFlowAndCascade(t *testing.T) {
	cfg := DefaultDynamicLeverageConfig()
	ctrl := NewDynamicLeverageController(cfg)

	// Toxic regime: vpin=0.65
	stToxic := ctrl.Compute(15.0, 0.65, 0.50, 0.10, false)
	if stToxic.EffectiveLeverage > 1.5 {
		t.Errorf("expected toxic leverage to de-leverage <= 1.5x, got %.2fx", stToxic.EffectiveLeverage)
	}
	if stToxic.RegimeName != "TOXIC_DEFENSE" {
		t.Errorf("expected TOXIC_DEFENSE regime, got %s", stToxic.RegimeName)
	}

	// Cascade regime: hawkes=0.95
	stCascade := ctrl.Compute(15.0, 0.20, 0.95, 0.10, false)
	if stCascade.EffectiveLeverage > 1.0 {
		t.Errorf("expected cascade leverage <= 1.0x, got %.2fx", stCascade.EffectiveLeverage)
	}
	if stCascade.RegimeName != "CASCADE_ALERT" {
		t.Errorf("expected CASCADE_ALERT regime, got %s", stCascade.RegimeName)
	}

	// Halted regime: circuit breaker tripped
	stHalted := ctrl.Compute(15.0, 0.20, 0.50, 2.10, true)
	if stHalted.EffectiveLeverage != 0.0 {
		t.Errorf("expected 0.0x leverage when halted, got %.2fx", stHalted.EffectiveLeverage)
	}
}

func TestDynamicLeverageController_MultiAssetSizing(t *testing.T) {
	cfg := DefaultDynamicLeverageConfig()
	ctrl := NewDynamicLeverageController(cfg)

	equity := 2000.0
	lev := 2.5
	numCoins := 4

	// SOL: price = 180.0
	solQty := ctrl.ComputeOrderSizeForSymbol("SOLUSDT", equity, lev, 180.0, numCoins)
	if solQty <= 0 {
		t.Errorf("expected positive SOL qty, got %.4f", solQty)
	}

	// DOGE: price = 0.165
	dogeQty := ctrl.ComputeOrderSizeForSymbol("DOGEUSDT", equity, lev, 0.165, numCoins)
	if dogeQty <= 0 || dogeQty != float64(int(dogeQty)) {
		t.Errorf("expected positive whole number DOGE qty (0 decimals), got %.2f", dogeQty)
	}

	// XRP: price = 0.54
	xrpQty := ctrl.ComputeOrderSizeForSymbol("XRPUSDT", equity, lev, 0.54, numCoins)
	if xrpQty <= 0 {
		t.Errorf("expected positive XRP qty, got %.2f", xrpQty)
	}

	// BNB: price = 580.0
	bnbQty := ctrl.ComputeOrderSizeForSymbol("BNBUSDT", equity, lev, 580.0, numCoins)
	if bnbQty <= 0 {
		t.Errorf("expected positive BNB qty, got %.2f", bnbQty)
	}
}

func TestSharedFillAccountingMakerAndTaker(t *testing.T) {
	dir := t.TempDir()
	cfg := DefaultDryRunConfig(dir)
	cfg.InitialCapital = 1000.0
	cfg.Symbols = []string{"BTCUSDT"}
	cfg.StateFile = filepath.Join(dir, "state.json")
	cfg.JournalFile = filepath.Join(dir, "journal.jsonl")
	cfg.DataDir = dir
	cfg.MakerFeeBps = 2.0
	cfg.TakerFeeBps = 5.0
	cfg.KylesLambda = 0.0
	cfg.ZeroFeeMaker = false

	eng, err := NewDryRunEngine(cfg, nil, nil)
	if err != nil {
		t.Fatalf("NewDryRunEngine: %v", err)
	}
	defer eng.Stop()

	// Test maker open + partial close, then taker close through shared applyFillLocked.
	eng.mu.Lock()
	eng.executeMakerFillLocked("BTCUSDT", 100.0, 2.0, "BUY", 1.0, "TEST_MAKER")
	pos := eng.state.Positions["BTCUSDT"]
	if pos == nil || pos.Size != 2.0 || pos.AvgEntryPrice != 100.0 || pos.MakerTrades != 1 {
		t.Fatalf("unexpected position after maker buy: %+v", pos)
	}
	eng.executeMakerFillLocked("BTCUSDT", 110.0, 1.0, "SELL", 1.0, "TEST_MAKER_EXIT")
	if pos.Size != 1.0 || pos.TotalTrades != 2 {
		t.Fatalf("unexpected position after partial maker sell: %+v", pos)
	}
	eng.applyFillLocked(fillParams{
		symbol: "BTCUSDT", price: 110.0, qty: 1.0, side: "SELL",
		role: "TAKER", feeUSDT: 110.0 * 1.0 * 5e-4, strategy: "TEST_TAKER_EXIT",
		closeSource: "TAKER_FILL", midPrice: 110.0,
	})
	if pos.Size != 0.0 || pos.TakerTrades != 1 || pos.TotalTrades != 3 {
		t.Fatalf("unexpected position after taker close: %+v", pos)
	}
	// Gross PnL: +$10 * 2 = +$20. Fees: maker open 200*2bps=0.04 + maker close 110*2bps=0.022 + taker close 110*5bps=0.055 = 0.117
	wantPnL := 20.0 - (0.04 + 0.022 + 0.055)
	if diff := eng.state.RealizedPnL - wantPnL; diff < -1e-6 || diff > 1e-6 {
		t.Fatalf("RealizedPnL = %.6f, want %.6f", eng.state.RealizedPnL, wantPnL)
	}
	eng.mu.Unlock()
}

func TestStaleRecalibErrorClearedAtStartupWhenDisabled(t *testing.T) {
	dir := t.TempDir()
	stateFile := filepath.Join(dir, "state.json")
	stale := `{"initial_capital":200,"cash":200,"equity":200,"peak_equity":200,"self_adaptation":{"status":"RECALIB_ERROR: no ticks"},"positions":{}}`
	if err := os.WriteFile(stateFile, []byte(stale), 0o644); err != nil {
		t.Fatal(err)
	}

	cfg := DefaultDryRunConfig(dir)
	cfg.InitialCapital = 200.0
	cfg.StateFile = stateFile
	cfg.JournalFile = filepath.Join(dir, "journal.jsonl")
	cfg.DataDir = dir
	cfg.AutoRecalibrate = false
	cfg.TargetDuration = 14 * 24 * time.Hour

	eng, err := NewDryRunEngine(cfg, nil, nil)
	if err != nil {
		t.Fatalf("NewDryRunEngine: %v", err)
	}
	defer eng.Stop()

	st := eng.State()
	if strings.Contains(st.SelfAdaptation.Status, "RECALIB_ERROR") {
		t.Fatalf("expected stale RECALIB_ERROR to be cleared at startup, got %q", st.SelfAdaptation.Status)
	}
}

// The engine's vol input to the leverage controller is the 15 min range (AtrBps, floored at 15), not the
// ~1 bp bid-ask spread, which always maxed the boost and never showed HIGH_VOLATILITY.
func TestEngineLeverageUsesRangeNotSpread(t *testing.T) {
	eng := benchEngine(t, "BTCUSDT")
	base := time.Now()
	px := 90000.0
	for i := 0; i < 50; i++ {
		px += float64((i*7)%11-5) * 0.5
		eng.evaluateQuotesAndGating("BTCUSDT", px, base.Add(time.Duration(i)*200*time.Millisecond))
	}
	eng.mu.RLock()
	defer eng.mu.RUnlock()
	got, atr := eng.state.Leverage.in[0], eng.symMicro["BTCUSDT"].AtrBps
	if atr < 15 || got != atr {
		t.Fatalf("leverage vol input = %.2f bps, want the range %.2f bps", got, atr)
	}
}
