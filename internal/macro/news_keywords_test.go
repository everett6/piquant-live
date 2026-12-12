package macro

import (
	"testing"
	"time"
)

func TestAnalyze_WholeWordMatching(t *testing.T) {
	p := NewNewsPipeline(t.TempDir(), "")
	now := time.Date(2026, 11, 10, 12, 0, 0, 0, time.UTC)
	cases := []struct {
		title, summary string
		wantExploit    bool
		wantSign       int // -1, 0, +1
	}{
		{"Ethereum Foundation announces global hackathon winners", "", false, 0},
		{"Canada pension fund highlights bond strategy", "", false, 0},
		{"Federal Reserve Board issues enforcement action with Ontario Bancorporation, Inc.",
			"The Board announced an enforcement action, highlighting gains in compliance.", false, 0},
		{"DeFi lending protocol hacked, $40M drained", "", true, -1},
		{"Bitcoin rally pushes price to record high", "", false, +1},
		{"Crypto liquidations top $1B as market slides", "", false, -1},
		{"EIP-7702 upgrade goes live on Ethereum mainnet", "", false, +1},
		{"Scaramucci says Bitcoin's price may drop into the low-$30,000 range: Report", // 2026-12-12 Cointelegraph
			"As Bitcoin faces a crisis, a post-quantum and post-AI upgrade is being explored.", false, -1},
	}
	for _, c := range cases {
		it := p.Analyze(c.title, c.summary, "test", "", now)
		sign := 0
		if it.SentimentScore > 0.05 {
			sign = 1
		} else if it.SentimentScore < -0.05 {
			sign = -1
		}
		if it.IsAdverseExploit != c.wantExploit || sign != c.wantSign {
			t.Errorf("%q: exploit=%v sentiment=%.2f, want exploit=%v sign=%d", c.title, it.IsAdverseExploit, it.SentimentScore, c.wantExploit, c.wantSign)
		}
	}
}

func TestContainsWord(t *testing.T) {
	n := normalizeWords("SEC sues exchange; Fed's rate-cut odds rise (CPI)")
	for _, w := range []string{"sec", "sues", "rate cut", "cpi", "fed"} {
		if !containsWord(n, w) {
			t.Errorf("expected %q to match", w)
		}
	}
	for _, w := range []string{"ex", "ate", "pi", "rate cuts"} {
		if containsWord(n, w) {
			t.Errorf("did not expect %q to match", w)
		}
	}
}

func TestMassiveSellOffOnlyForCrashEvents(t *testing.T) {
	crash := []string{ // the kinds of event behind past market-wide crashes
		"Bybit hacked: $1.5 billion in ETH stolen from cold wallet",
		"USDC loses its dollar peg after Silicon Valley Bank exposure",
		"Tether depegs to $0.95 as redemptions surge",
		"Binance halts all withdrawals amid insolvency",
		"Kraken files for bankruptcy",
		"China bans all crypto transactions and mining",
		"Russia invades Ukraine, bitcoin tumbles",
		"Researchers say Bitcoin's secp256k1 keys cracked by quantum computer",
		"Ethereum suffers consensus bug, chain split on mainnet",
		"Tether collapses as reserves run dry",
	}
	for _, h := range crash {
		if !massiveSellOff(h) {
			t.Errorf("crash headline missed: %q", h)
		}
	}
	noise := []string{ // look-alikes that must not move the book
		"Retailer probes breach as hackers demand $80 million in bitcoin",
		"Small DeFi protocol drained of $9.9M in exploit",
		"Bank's $133M hack tops monthly crypto thefts",
		"How an exchange reopened trading after the $1.5B Bybit hack",
		"Judge sets deadline to return crypto from exchange hack",
		"Hacker returns $600M stolen from bridge",
		"Can AI break Bitcoin's cryptography without quantum computers?",
		"AI labs found flaw in weaker version of elliptic curve cryptography",
		"Quantum fears rattle bitcoin as experts warn on encryption",
		"Regulator to review USD1 stablecoin depeg",
		"Fed cuts rates by 50 basis points",
		"Validators halt blockchain to patch security flaw",
		"Bank bans crypto purchases on credit cards",
		"Coinbase pauses withdrawals for scheduled maintenance",
		"Binance denies rumors it halted withdrawals",
		"Unconfirmed: Kraken insolvent, says anonymous account",
		"Bitcoin long liquidations near $10 billion in Q4, second-highest on record",
	}
	for _, h := range noise {
		if massiveSellOff(h) {
			t.Errorf("false alarm: %q", h)
		}
	}
	if got := maxUSD("$1.5b and $600 million and $9.9m"); got != 1.5e9 {
		t.Errorf("maxUSD = %v, want 1.5e9", got)
	}
}
