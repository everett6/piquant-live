package macro

import (
	"fmt"
	"os"
	"path/filepath"
	"sync"
	"testing"
	"time"
)

func TestNewsPipeline_EmbeddedFallback(t *testing.T) {
	tmpDir, err := os.MkdirTemp("", "news_test_*")
	if err != nil {
		t.Fatalf("failed to create temp dir: %v", err)
	}
	defer os.RemoveAll(tmpDir)

	// A live pipeline must start empty: sample headlines are not real news.
	if live := NewNewsPipeline(tmpDir, "").GetRecentNews(10); len(live) != 0 {
		t.Fatalf("live pipeline preloaded with %d sample headlines", len(live))
	}
	recent := getEmbeddedFallbackNews()
	if len(recent) == 0 {
		t.Fatalf("expected embedded sample news items, got 0")
	}

	foundMacro := false
	foundMicro := false
	for _, it := range recent {
		if it.Scope == ScopeMacro {
			foundMacro = true
		}
		if it.Scope == ScopeMicro {
			foundMicro = true
		}
	}
	if !foundMacro || !foundMicro {
		t.Fatalf("expected both macro and micro news items in fallback set")
	}
}

func TestNewsPipeline_Analyze_NLP(t *testing.T) {
	tmpDir, err := os.MkdirTemp("", "news_nlp_test_*")
	if err != nil {
		t.Fatalf("failed to create temp dir: %v", err)
	}
	defer os.RemoveAll(tmpDir)

	pipeline := NewNewsPipeline(tmpDir, "")
	now := time.Now().UTC()

	// 1. Critical Exploit on Solana
	exploitItem := pipeline.Analyze(
		"Major Solana Cross-Chain Bridge Exploit: $120M Drained by Hacker",
		"Protocol contracts were drained using a flash loan attack vulnerability.",
		"DeFi Security",
		"https://example.com/exploit",
		now,
	)
	if exploitItem.Scope != ScopeMicro {
		t.Errorf("expected ScopeMicro, got %s", exploitItem.Scope)
	}
	if exploitItem.Category != CatExploitHack {
		t.Errorf("expected CatExploitHack, got %s", exploitItem.Category)
	}
	if exploitItem.Impact != ImpactUrgentCritical {
		t.Errorf("expected ImpactUrgentCritical, got %s", exploitItem.Impact)
	}
	if !exploitItem.IsAdverseExploit {
		t.Errorf("expected IsAdverseExploit == true")
	}
	if exploitItem.SentimentScore >= -0.5 {
		t.Errorf("expected deeply negative sentiment, got %.2f", exploitItem.SentimentScore)
	}
	foundSOL := false
	for _, sym := range exploitItem.AffectedSymbols {
		if sym == "SOLUSDT" {
			foundSOL = true
		}
	}
	if !foundSOL {
		t.Errorf("expected SOLUSDT in affected symbols, got %v", exploitItem.AffectedSymbols)
	}

	// 2. Protocol Upgrade on Ethereum
	upgradeItem := pipeline.Analyze(
		"Ethereum Core Devs Announce Pectra Mainnet Upgrade Launch Date",
		"All node validators report green tests for upcoming EIP enhancements.",
		"EthResearch",
		"https://example.com/pectra",
		now,
	)
	if upgradeItem.Scope != ScopeMicro {
		t.Errorf("expected ScopeMicro, got %s", upgradeItem.Scope)
	}
	if upgradeItem.Category != CatProtocolUpgrade {
		t.Errorf("expected CatProtocolUpgrade, got %s", upgradeItem.Category)
	}
	if upgradeItem.SentimentScore <= 0 {
		t.Errorf("expected positive sentiment, got %.2f", upgradeItem.SentimentScore)
	}

	// 3. Fed Dovish Monetary Policy (Macro)
	fedItem := pipeline.Analyze(
		"Fed Signals Aggressive Rate Cut as Core CPI Inflation Cools",
		"Powell noted economic progress toward target with dovish ease stance.",
		"Bloomberg",
		"https://example.com/fed",
		now,
	)
	if fedItem.Scope != ScopeMacro {
		t.Errorf("expected ScopeMacro, got %s", fedItem.Scope)
	}
	if fedItem.Category != CatMonetaryPolicy {
		t.Errorf("expected CatMonetaryPolicy, got %s", fedItem.Category)
	}
	if fedItem.SentimentScore <= 0.5 {
		t.Errorf("expected strong positive sentiment for dovish cut, got %.2f", fedItem.SentimentScore)
	}
}

func TestNewsPipeline_OnlyMassiveSellOffBlocksBuys(t *testing.T) {
	pipeline := NewNewsPipeline(t.TempDir(), "")
	now := time.Now().UTC()

	// A small exploit is shown but changes nothing: no bid kill, no spread widening.
	pipeline.IngestRawHeadline("Solana Lending Protocol Exploit: $50M Stolen in Reentrancy Attack",
		"Security researchers confirm bridge drained.", "CertiK Alert", "", now.Add(-2*time.Minute))
	report := pipeline.Evaluate(now)
	if len(report.SymbolBidKills) != 0 || report.SellOff != nil {
		t.Fatalf("small exploit must not block trading: kills=%v sellOff=%v", report.SymbolBidKills, report.SellOff)
	}
	for sym, m := range report.SpreadMultipliers {
		if m != 1.0 {
			t.Errorf("no news spread widening expected, %s = %.2f", sym, m)
		}
	}

	// A massive one blocks buys market-wide for the whole window, then stops.
	pipeline.IngestRawHeadline("Binance halts all withdrawals amid insolvency", "", "Wire", "", now.Add(-time.Hour))
	report = pipeline.Evaluate(now)
	if report.SellOff == nil || !report.SymbolBidKills["BTCUSDT"] || !report.SymbolBidKills["ETHUSDT"] {
		t.Fatalf("massive sell-off must block BTC and ETH buys: kills=%v", report.SymbolBidKills)
	}
	if later := pipeline.Evaluate(now.Add(SellOffWindow)); later.SellOff != nil || len(later.SymbolBidKills) != 0 {
		t.Fatalf("guard must end after the window: kills=%v", later.SymbolBidKills)
	}
}

// A Pi that boots with an old date must not read a cached sell-off as "just happened" and flatten.
func TestSellOffFromOurFutureIsIgnored(t *testing.T) {
	pipeline := NewNewsPipeline(t.TempDir(), "")
	now := time.Now().UTC()
	pipeline.IngestRawHeadline("Binance halts all withdrawals amid insolvency", "", "Wire", "", now.Add(-time.Hour))
	if rep := pipeline.Evaluate(now.Add(-48 * time.Hour)); rep.SellOff != nil || len(rep.SymbolBidKills) != 0 {
		t.Fatalf("headline from 47 h in our future counted: sellOff=%v", rep.SellOff)
	}
}

func TestNewsPipeline_TimeDecay(t *testing.T) {
	tmpDir, err := os.MkdirTemp("", "news_decay_test_*")
	if err != nil {
		t.Fatalf("failed to create temp dir: %v", err)
	}
	defer os.RemoveAll(tmpDir)

	pipeline := NewNewsPipeline(tmpDir, "")
	now := time.Now().UTC()

	// Ingest high-impact macro news 1 minute ago
	pipeline.Ingest(NewsItem{
		ID:              "macro_test_rate_cut",
		Timestamp:       now.Add(-1 * time.Minute),
		Scope:           ScopeMacro,
		Category:        CatMonetaryPolicy,
		Impact:          ImpactUrgentHigh,
		Title:           "Emergency Rate Cut Approved",
		SentimentScore:  0.80,
		UrgencyScore:    0.90,
		ConfidenceScore: 0.95,
	})

	repImmediate := pipeline.Evaluate(now)
	macroScoreImm := repImmediate.MacroSentiment
	if macroScoreImm <= 0.40 {
		t.Errorf("expected high immediate macro sentiment, got %.2f", macroScoreImm)
	}

	// 2 hours later, macro score should have decayed substantially
	rep2Hours := pipeline.Evaluate(now.Add(2 * time.Hour))
	if rep2Hours.MacroSentiment >= macroScoreImm {
		t.Errorf("expected decayed macro sentiment after 2 hours (was %.2f, now %.2f)", macroScoreImm, rep2Hours.MacroSentiment)
	}
}

func TestNewsPipeline_CachePersistence(t *testing.T) {
	tmpDir, err := os.MkdirTemp("", "news_cache_test_*")
	if err != nil {
		t.Fatalf("failed to create temp dir: %v", err)
	}
	defer os.RemoveAll(tmpDir)

	p1 := NewNewsPipeline(tmpDir, "")
	item := NewsItem{
		ID:              "custom_test_item",
		Timestamp:       time.Now().UTC(),
		Scope:           ScopeMicro,
		Category:        CatProtocolUpgrade,
		Impact:          ImpactUrgentMedium,
		Title:           "Custom Test Item for Disk Persistence",
		AffectedSymbols: []string{"BTCUSDT"},
		SentimentScore:  0.65,
		UrgencyScore:    0.80,
		ConfidenceScore: 0.90,
	}
	p1.Ingest(item)

	// Verify file exists on disk
	cacheFile := filepath.Join(tmpDir, "macro", "news_cache.json")
	if _, err := os.Stat(cacheFile); os.IsNotExist(err) {
		t.Fatalf("cache file %s was not created", cacheFile)
	}

	// New pipeline loading from same dir should have item
	p2 := NewNewsPipeline(tmpDir, "")
	recent := p2.GetRecentNews(10)
	found := false
	for _, it := range recent {
		if it.ID == "custom_test_item" {
			found = true
			break
		}
	}
	if !found {
		t.Errorf("expected to find custom_test_item after reloading cache")
	}
}

func TestNewsPipeline_ConcurrentRace(t *testing.T) {
	tmpDir, err := os.MkdirTemp("", "news_concurrency_*")
	if err != nil {
		t.Fatalf("failed to create temp dir: %v", err)
	}
	defer os.RemoveAll(tmpDir)

	pipeline := NewNewsPipeline(tmpDir, "")
	var wg sync.WaitGroup

	now := time.Now().UTC()

	// Spawn readers
	for i := 0; i < 4; i++ {
		wg.Add(1)
		go func() {
			defer wg.Done()
			for j := 0; j < 50; j++ {
				_ = pipeline.Evaluate(now)
				_ = pipeline.GetRecentNews(5)
			}
		}()
	}

	// Spawn writers
	for i := 0; i < 2; i++ {
		wg.Add(1)
		go func(workerID int) {
			defer wg.Done()
			for j := 0; j < 25; j++ {
				pipeline.IngestRawHeadline(
					"Headline from worker",
					"Summary text here with btc and eth",
					"TestFeed",
					"http://test.com",
					now,
				)
			}
		}(i)
	}

	wg.Wait()
}

func TestNewsPipeline_StablecoinDepeg(t *testing.T) {
	tmpDir, err := os.MkdirTemp("", "news_depeg_test_*")
	if err != nil {
		t.Fatalf("failed to create temp dir: %v", err)
	}
	defer os.RemoveAll(tmpDir)

	pipeline := NewNewsPipeline(tmpDir, "")
	now := time.Now().UTC()

	item := pipeline.Analyze(
		"Market Shock: USDT Breaks Peg to $0.94 Amid Heavy Redemptions",
		"Tether reserves questioned as stablecoin liquidity pool experiences massive imbalance.",
		"Wire",
		"https://example.com/depeg",
		now,
	)

	if item.Scope != ScopeMacro {
		t.Errorf("expected ScopeMacro for stablecoin depeg, got %s", item.Scope)
	}
	if item.Impact != ImpactUrgentCritical {
		t.Errorf("expected ImpactUrgentCritical, got %s", item.Impact)
	}
	if !item.IsAdverseExploit {
		t.Errorf("expected IsAdverseExploit == true")
	}
	if item.SentimentScore > -0.80 {
		t.Errorf("expected deeply negative sentiment, got %.2f", item.SentimentScore)
	}
	if len(item.AffectedSymbols) == 0 {
		t.Errorf("expected all major symbols affected by stablecoin depeg")
	}
}

// Concurrent ingests (feed sync plus a dashboard POST) must leave every headline in the on-disk cache:
// an older snapshot must never be written last.
func TestNewsPipeline_ConcurrentIngestKeepsCache(t *testing.T) {
	dir := t.TempDir()
	p := NewNewsPipeline(dir, "")
	base := time.Now().UTC().Add(-time.Hour)
	var wg sync.WaitGroup
	for i := 0; i < 40; i++ {
		wg.Add(1)
		go func(i int) {
			defer wg.Done()
			p.Ingest(NewsItem{ID: fmt.Sprintf("n%d", i), Title: fmt.Sprintf("headline %d", i), Timestamp: base.Add(time.Duration(i) * time.Second)})
		}(i)
	}
	wg.Wait()
	if got := len(NewNewsPipeline(dir, "").GetRecentNews(100)); got != 40 {
		t.Fatalf("cache reloaded %d headlines, want 40", got)
	}
}

// The same crash story seen twice (another feed, or re-stamped) is one event: one sell-off ID, one item.
func TestSameHeadlineTwiceIsOneEvent(t *testing.T) {
	dir := t.TempDir()
	p := NewNewsPipeline(dir, "")
	now := time.Now().UTC()
	p.IngestRawHeadline("Binance halts withdrawals after exploit", "", "A", "", now.Add(-30*time.Minute))
	first := p.Evaluate(now).SellOff
	p.IngestRawHeadline("Binance halts withdrawals after exploit", "", "B", "", now.Add(-20*time.Minute))
	second := p.Evaluate(now).SellOff
	if n := len(p.GetRecentNews(10)); n != 1 || first == nil || second == nil || first.ID != second.ID {
		t.Fatalf("items=%d first=%v second=%v", n, first, second)
	}
}
