package paper

import (
	"context"
	"errors"
	"math"
	"sync/atomic"
	"testing"
	"time"

	"piquant-live/internal/engine"
)

func TestEmergencyFlattenKeepsUnpricedPositions(t *testing.T) {
	eng, err := NewDryRunEngine(testDryRunConfig(t.TempDir()), engine.NewSPSCRing(64), nil)
	if err != nil {
		t.Fatal(err)
	}
	eng.mu.Lock()
	defer eng.mu.Unlock()
	eng.state.Positions["BTCUSDT"] = &Position{Symbol: "BTCUSDT", Size: 0.001, AvgEntryPrice: 60000, UnrealizedPnL: 3}
	eng.state.Positions["ETHUSDT"] = &Position{Symbol: "ETHUSDT", Size: -0.1, AvgEntryPrice: 3000}
	eng.symMicro["ETHUSDT"].LastMid = 3000
	eng.emergencyFlattenLocked("test")
	if eng.state.Positions["ETHUSDT"].Size != 0 {
		t.Fatal("the last mid must serve as the mark")
	}
	if eng.state.Positions["BTCUSDT"].Size == 0 {
		t.Fatal("a position without any price was closed")
	}
	if eng.state.UnrealizedPnL != 3 || math.Abs(eng.state.Equity-eng.state.Cash-3) > 1e-9 {
		t.Fatalf("open position dropped from equity: unrealized=%v equity=%v cash=%v", eng.state.UnrealizedPnL, eng.state.Equity, eng.state.Cash)
	}
}

func TestEntryRebateCountsInRoundTrip(t *testing.T) {
	eng, err := NewDryRunEngine(testDryRunConfig(t.TempDir()), engine.NewSPSCRing(64), nil)
	if err != nil {
		t.Fatal(err)
	}
	st := eng.state
	applyJournalRecord(&st, TradeRecord{Symbol: "BTCUSDT", Side: "BUY", Role: "MAKER", Price: 50000, Size: 0.001, ValueUSDT: 50, FeeUSDT: -0.01})
	if pos := st.Positions["BTCUSDT"]; pos == nil || math.Abs(pos.EntryFeesUSDT+0.01) > 1e-9 {
		t.Fatalf("entry rebate lost: %+v", pos)
	}
}

func TestUnknownSymbolEventIsIgnored(t *testing.T) {
	eng, err := NewDryRunEngine(testDryRunConfig(t.TempDir()), engine.NewSPSCRing(64), nil)
	if err != nil {
		t.Fatal(err)
	}
	eng.processMarketEvent(&engine.MarketEvent{Price: 50000, Size: 1, SymbolID: 9, Timestamp: time.Now().UnixNano()})
	for s, sm := range eng.symMicro {
		if sm.LastMid != 0 {
			t.Fatalf("event for an unknown symbol reached %s", s)
		}
	}
}

func TestLatencyMonitorWaitsForItsProbe(t *testing.T) {
	m := NewLatencyMonitor("wss://example.invalid", time.Hour)
	var done atomic.Bool
	m.probe = func(ctx context.Context, _ string) (time.Duration, error) {
		<-ctx.Done()
		time.Sleep(20 * time.Millisecond)
		done.Store(true)
		return 0, errors.New("stopped")
	}
	ctx, cancel := context.WithCancel(context.Background())
	m.Start(ctx)
	cancel()
	m.Wait()
	if !done.Load() {
		t.Fatal("Wait returned before the probe loop ended")
	}
}

func TestExitInPiecesIsOneWin(t *testing.T) {
	eng, err := NewDryRunEngine(testDryRunConfig(t.TempDir()), engine.NewSPSCRing(64), nil)
	if err != nil {
		t.Fatal(err)
	}
	eng.mu.Lock()
	eng.applyFillLocked(fillParams{symbol: "BTCUSDT", price: 100, qty: 1, side: "BUY", role: "MAKER", midPrice: 100})
	for i := 0; i < 4; i++ {
		eng.applyFillLocked(fillParams{symbol: "BTCUSDT", price: 110, qty: 0.25, side: "SELL", role: "MAKER", midPrice: 110})
	}
	w, l := eng.state.WinningTrades, eng.state.LosingTrades
	eng.mu.Unlock()
	if w != 1 || l != 0 {
		t.Fatalf("live: one round trip closed in 4 pieces counted as %d wins, %d losses", w, l)
	}
	st := DryRunState{} // the restart replay path
	applyJournalRecord(&st, TradeRecord{Symbol: "BTCUSDT", Side: "BUY", Role: "MAKER", Price: 100, Size: 1, ValueUSDT: 100})
	for i := 0; i < 4; i++ {
		applyJournalRecord(&st, TradeRecord{Symbol: "BTCUSDT", Side: "SELL", Role: "MAKER", Price: 110, Size: 0.25,
			ValueUSDT: 27.5, PnLRealized: 2.5})
	}
	if st.WinningTrades != 1 || st.LosingTrades != 0 {
		t.Fatalf("replay: counted %d wins", st.WinningTrades)
	}
}

func TestNewsFlattenPullsRestingQuotes(t *testing.T) {
	eng, err := NewDryRunEngine(testDryRunConfig(t.TempDir()), engine.NewSPSCRing(64), nil)
	if err != nil {
		t.Fatal(err)
	}
	eng.mu.Lock()
	defer eng.mu.Unlock()
	eng.activeOrders["BTCUSDT"] = []*ActiveMakerOrder{{Side: "SELL", Price: 110, Size: 0.5}}
	eng.emergencyFlattenLocked("News_Massive_SellOff")
	if n := len(eng.activeOrders["BTCUSDT"]); n != 0 {
		t.Fatalf("flatten left %d resting quotes that can still fill", n)
	}
}
