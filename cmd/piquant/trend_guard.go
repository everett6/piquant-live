package main

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"sync"
	"time"

	"piquant-live/internal/alert"
	"piquant-live/internal/collect"
	"piquant-live/internal/execution"
	"piquant-live/internal/trend"
)

// trendMu serialises every load-change-save of trend_state.json inside the engine process: the hourly ledger update
// (runTrendCore) and the minute-by-minute emergency check (runEmergencyWatch).
var trendMu sync.Mutex

// runEmergencyWatch checks every ledger once a minute against live Coinbase spot prices and flattens any ledger at
// its emergency drawdown (trend.EmergencyCheck). A failed price fetch is logged and retried at the next minute, with
// an alert after 10 in a row; no ledger is touched without the BTC and ETH prices.
func runEmergencyWatch(ctx context.Context, dir string, al *alert.Alerter) {
	client := execution.NewOptimizedHTTPClient(10 * time.Second)
	path := filepath.Join(dir, "trend_state.json")
	tick := time.NewTicker(time.Minute)
	defer tick.Stop()
	priceFails := 0
	for {
		select {
		case <-ctx.Done():
			return
		case <-tick.C:
		}
		var (
			pxB, pxE, pxS    float64
			errB, errE, errS error
			wg               sync.WaitGroup
		)
		wg.Add(3)
		go func() { defer wg.Done(); pxB, errB = spotPrice(ctx, client, "BTC-USD") }()
		go func() { defer wg.Done(); pxE, errE = spotPrice(ctx, client, "ETH-USD") }()
		go func() { defer wg.Done(); pxS, errS = spotPrice(ctx, client, "SOL-USD") }()
		wg.Wait()
		if err := errors.Join(errB, errE, errS); err != nil {
			fmt.Fprintln(os.Stderr, "[GUARD] price fetch:", err)
			if priceFails++; priceFails >= 10 {
				al.Send("trend-guard-price", "Emergency stop has no prices", fmt.Sprintf(
					"%d price checks in a row failed:\n%v", priceFails, err))
			}
		} else {
			priceFails = 0
		}
		if errB != nil || errE != nil {
			continue
		}
		if errS != nil {
			pxS = 0
		}
		fired, err := emergencyPass(path, pxB, pxE, pxS, time.Now())
		if err != nil {
			fmt.Fprintln(os.Stderr, "[GUARD]", err)
			al.Send("trend-guard-state", "Emergency stop cannot use trend_state.json",
				err.Error()+"\n\nThe ledgers are not updated or protected until the file can be read and written.")
		}
		if len(fired) > 0 {
			msg := strings.Join(fired, "\n")
			fmt.Println("[GUARD] emergency stop\n" + msg)
			al.Send("trend-emergency", "PiQuant: emergency stop on a paper ledger", msg)
		}
	}
}

// emergencyPass loads the state, runs the check and saves only when a ledger was stopped.
func emergencyPass(path string, pxB, pxE, pxS float64, now time.Time) ([]string, error) {
	trendMu.Lock()
	defer trendMu.Unlock()
	st, err := trend.Load(path)
	if err != nil {
		return nil, fmt.Errorf("load: %w", err)
	}
	if st == nil {
		return nil, nil
	}
	fired := st.EmergencyCheckAll(pxB, pxE, pxS, now)
	if len(fired) > 0 {
		if err := st.Save(path); err != nil {
			return fired, fmt.Errorf("save: %w", err)
		}
	}
	return fired, nil
}

// spotPrice reads the last trade price from Coinbase Exchange's public ticker.
func spotPrice(ctx context.Context, client *http.Client, product string) (float64, error) {
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, collect.CoinbaseCandlesBase+"/products/"+product+"/ticker", nil)
	if err != nil {
		return 0, err
	}
	req.Header.Set("User-Agent", "piquant")
	resp, err := client.Do(req)
	if err != nil {
		return 0, err
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		return 0, fmt.Errorf("%s ticker: HTTP %d", product, resp.StatusCode)
	}
	var t struct {
		Price string `json:"price"`
	}
	if err := json.NewDecoder(resp.Body).Decode(&t); err != nil {
		return 0, err
	}
	p, err := strconv.ParseFloat(t.Price, 64)
	if err != nil || p <= 0 {
		return 0, fmt.Errorf("%s ticker: bad price %q", product, t.Price)
	}
	return p, nil
}
