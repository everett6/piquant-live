package paper

import (
	"bufio"
	"context"
	"encoding/json"
	"errors"
	"math"
	"os"
	"path/filepath"
	"strings"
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

func TestJournalWithLongZeroTailStillReplays(t *testing.T) {
	cfg := testDryRunConfig(t.TempDir())
	rec, _ := json.Marshal(TradeRecord{Symbol: "BTCUSDT", Side: "BUY", Price: 100, Size: 1})
	_ = os.MkdirAll(filepath.Dir(cfg.JournalFile), 0o755)
	if err := os.WriteFile(cfg.JournalFile, append(append(rec, '\n'), make([]byte, 70000)...), 0o644); err != nil {
		t.Fatal(err)
	}
	eng := &DryRunEngine{cfg: cfg}
	recs, err := eng.readJournalRecords()
	if err != nil || len(recs) != 1 {
		t.Fatalf("got %d records, err %v; want 1", len(recs), err)
	}
}

func TestFrozenCoinLosesItsQuotesWhileTheOtherTicks(t *testing.T) {
	eng, err := NewDryRunEngine(testDryRunConfig(t.TempDir()), engine.NewSPSCRing(64), nil)
	if err != nil {
		t.Fatal(err)
	}
	now := time.Now()
	eng.lastTickTime = now // ETH keeps the feed-wide timer fresh
	eng.symTick = map[string]time.Time{"BTCUSDT": now.Add(-11 * time.Second), "ETHUSDT": now}
	eng.activeOrders["BTCUSDT"] = []*ActiveMakerOrder{{Side: "BUY", Price: 100, Size: 1}}
	eng.activeOrders["ETHUSDT"] = []*ActiveMakerOrder{{Side: "BUY", Price: 10, Size: 1}}
	eng.checkFeedLiveness()
	if len(eng.activeOrders["BTCUSDT"]) != 0 || len(eng.activeOrders["ETHUSDT"]) != 1 {
		t.Fatalf("BTC quotes %d (want 0), ETH quotes %d (want 1)", len(eng.activeOrders["BTCUSDT"]), len(eng.activeOrders["ETHUSDT"]))
	}
}

func TestHandshakeNeedsTheRightAccept(t *testing.T) {
	const key = "dGhlIHNhbXBsZSBub25jZQ==" // RFC 6455 example
	ok := "HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nSec-WebSocket-Accept: s3pPLMBiTxaQ9kYGzzhZRbK+xOo=\r\n\r\n"
	if err := readWSHandshake(bufio.NewReader(strings.NewReader(ok)), key); err != nil {
		t.Fatal(err)
	}
	for _, bad := range []string{
		"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\n\r\n",                    // no Accept
		"HTTP/1.1 101 Switching Protocols\r\nSec-WebSocket-Accept: AAAA\r\n\r\n",            // wrong Accept
		"HTTP/1.1 200 OK 101\r\nSec-WebSocket-Accept: s3pPLMBiTxaQ9kYGzzhZRbK+xOo=\r\n\r\n", // "101" not the status
	} {
		if readWSHandshake(bufio.NewReader(strings.NewReader(bad)), key) == nil {
			t.Errorf("accepted %q", bad)
		}
	}
}

func TestBadFillIsRejected(t *testing.T) {
	eng, err := NewDryRunEngine(testDryRunConfig(t.TempDir()), engine.NewSPSCRing(64), nil)
	if err != nil {
		t.Fatal(err)
	}
	before := eng.state.Cash
	for _, p := range []fillParams{
		{symbol: "BTCUSDT", price: math.NaN(), qty: 1, side: "BUY"},
		{symbol: "BTCUSDT", price: math.Inf(1), qty: 1, side: "BUY"},
		{symbol: "BTCUSDT", price: 100, qty: -1, side: "BUY"},
		{symbol: "BTCUSDT", price: 0, qty: 1, side: "BUY"},
	} {
		eng.applyFillLocked(p)
	}
	if pos := eng.state.Positions["BTCUSDT"]; eng.state.Cash != before || pos != nil && pos.Size != 0 {
		t.Fatalf("bad fill changed the book: cash %v -> %v", before, eng.state.Cash)
	}
	if eng.badFills != 3 { // first one logged, the next three counted for the next log line
		t.Fatalf("rejected-fill log not rate-limited: %d pending", eng.badFills)
	}
}

// A NaN edge/slippage (telemetry only) is zeroed and the fill still applies: dropping it would leave a
// stop-loss exit unfilled. Nothing NaN may reach the saved state; a negative fee (maker rebate) stays valid.
func TestFillWithNaNEdgeOrSlippageStillFillsWithZeroedTelemetry(t *testing.T) {
	eng, err := NewDryRunEngine(testDryRunConfig(t.TempDir()), engine.NewSPSCRing(64), nil)
	if err != nil {
		t.Fatal(err)
	}
	for _, p := range []fillParams{
		{symbol: "BTCUSDT", price: 100, qty: 1, side: "BUY", edgeBps: math.NaN()},
		{symbol: "BTCUSDT", price: 100, qty: 1, side: "BUY", slippageBps: math.Inf(1)},
		{symbol: "BTCUSDT", price: 100, qty: 1, side: "BUY", edgeBps: math.Inf(-1)},
	} {
		eng.applyFillLocked(p)
	}
	if pos := eng.state.Positions["BTCUSDT"]; pos == nil || pos.Size != 3 {
		t.Fatalf("fills with NaN/Inf telemetry were dropped: %+v", pos)
	}
	if _, err := json.Marshal(eng.state); err != nil {
		t.Fatalf("NaN reached the saved state: %v", err)
	}
	eng.applyFillLocked(fillParams{symbol: "BTCUSDT", price: 100, qty: 1, side: "SELL", edgeBps: math.NaN()})
	if pos := eng.state.Positions["BTCUSDT"]; pos == nil || pos.Size != 2 {
		t.Fatalf("exit with NaN edge did not reduce the position: %+v", pos)
	}
	// Maker rebate: negative fee is legitimate and must still fill.
	eng.applyFillLocked(fillParams{symbol: "BTCUSDT", price: 100, qty: 1, side: "BUY", feeUSDT: -0.5, edgeBps: 2, slippageBps: 0})
	if pos := eng.state.Positions["BTCUSDT"]; pos == nil || pos.Size != 3 {
		t.Fatalf("rebate fill rejected or wrong size: %+v", pos)
	}
}
