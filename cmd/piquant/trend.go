package main

import (
	"context"
	"encoding/json"
	"flag"
	"fmt"
	"net/http"
	"os"
	"os/signal"
	"path/filepath"
	"sync"
	"syscall"
	"time"

	"piquant-live/internal/carry"
	"piquant-live/internal/collect"
	"piquant-live/internal/execution"
	"piquant-live/internal/macro"
	"piquant-live/internal/paper"
	"piquant-live/internal/trend"
	"piquant-live/internal/trendcache"
)

// prereg6Date is the PREREG6 registration date: days up to and including it only seed the SMA.
const prereg6Date = "2026-11-11"

// runTrend runs the PREREG6 forward paper test of the SMA50 trend filter (T1 spot 1x, T2 futures 2x, BH).
// It is a standalone ledger: no orders, no effect on the paper engine.
func runTrend(args []string) error {
	fs := flag.NewFlagSet("trend", flag.ContinueOnError)
	home, _ := os.UserHomeDir()
	dir := fs.String("dir", defaultTrendDir(), "state directory")
	carryDir := fs.String("carry-dir", filepath.Join(home, "piquant-collect", "carry"), "carry state directory for S36 blend")
	dtb3Path := fs.String("dtb3", filepath.Join(home, "piquant-data", "macro", "DTB3.csv"), "FRED DTB3 CSV path")
	once := fs.Bool("once", false, "advance once and exit")
	report := fs.Bool("report", false, "print the scorecard and exit")
	blend := fs.Bool("blend", false, "include S36_qd_carry_blend composite scorecard + ping execution plan")
	pingSample := fs.Bool("ping", false, "measure live exchange ping for S36 execution guidance (only with --blend)")
	reset := fs.String("reset", "", "restart one variant flat at equity 1 (e.g. after its kill switch) and exit")
	metrics := fs.Bool("metrics", false, "print regime gate precision/recall metrics and exit")
	if err := fs.Parse(args); err != nil {
		return err
	}

	// Single TrendCache instance for the entire invocation
	trendCache := trendcache.NewTrendCache()

	if *metrics {
		trendPath := filepath.Join(*dir, "trend_state.json")
		st, err := trendCache.GetTrendState(trendPath)
		if err != nil {
			return err
		}
		if st == nil {
			return fmt.Errorf("no state in %s", *dir)
		}
		return printRegimeMetrics(st, regimeMetricsPath(trendPath))
	}
	if *reset != "" {
		path := filepath.Join(*dir, "trend_state.json")
		st, err := trendCache.GetTrendState(path)
		if err != nil || st == nil {
			return fmt.Errorf("no state in %s: %v", *dir, err)
		}
		if err := st.Reset(*reset); err != nil {
			return err
		}
		fmt.Printf("[TREND] %s reset to flat, equity 1\n", *reset)
		if err := st.Save(path); err != nil {
			return err
		}
		trendCache.InvalidateTrend()
		return nil
	}
	if *report {
		st, err := trendCache.GetTrendState(filepath.Join(*dir, "trend_state.json"))
		if err != nil {
			return err
		}
		if st == nil {
			return fmt.Errorf("no state in %s", *dir)
		}
		if *blend {
			return printTrendWithBlend(context.Background(), st, *carryDir, *dtb3Path, *pingSample)
		}
		return printTrend(st)
	}
	path := filepath.Join(*dir, "trend_state.json")
	st, err := trendCache.GetTrendState(path)
	if err != nil {
		return err
	}
	if merr := trend.RegimeMetrics.Load(regimeMetricsPath(path)); merr != nil {
		fmt.Fprintln(os.Stderr, "[TREND] load regime metrics:", merr)
	}
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()
	client := execution.NewOptimizedHTTPClient(20 * time.Second)
	for {
		st, err = advanceTrend(ctx, client, st, path, trendCache)
		if err != nil {
			fmt.Fprintln(os.Stderr, "[TREND]", err)
		} else if *blend {
			if perr := printTrendWithBlend(ctx, st, *carryDir, *dtb3Path, *pingSample); perr != nil {
				fmt.Fprintln(os.Stderr, "[TREND]", perr)
			}
		} else if perr := printTrend(st); perr != nil {
			fmt.Fprintln(os.Stderr, "[TREND]", perr)
		}
		if *once {
			return err
		}
		next := time.Now().UTC().Truncate(24 * time.Hour).Add(24*time.Hour + 5*time.Minute)
		if err != nil {
			next = time.Now().Add(10 * time.Minute)
		}
		select {
		case <-ctx.Done():
			return nil
		case <-time.After(time.Until(next)):
		}
	}
}

func advanceTrend(ctx context.Context, client *http.Client, st *trend.State, path string, trendCache *trendcache.TrendCache) (*trend.State, error) {
	return applyTrend(fetchTrend(ctx, client), st, path, trendCache)
}

// trendFetch holds one pass's network results, fetched without trendMu so the emergency watch never waits on it.
type trendFetch struct {
	now                               time.Time
	rows, ethRows, solRows, gb, ge    []collect.CandleRow
	err, ethErr, solErr, gbErr, geErr error
}

func fetchTrend(ctx context.Context, client *http.Client) trendFetch {
	now := time.Now().UTC()
	dailyStart := now.AddDate(0, 0, -299)
	g0 := now.Add(-299 * 6 * time.Hour)

	var (
		rows, ethRows, solRows, gb, ge    []collect.CandleRow
		err, ethErr, solErr, gbErr, geErr error
		wg                                sync.WaitGroup
	)
	wg.Add(5)
	go func() {
		defer wg.Done()
		rows, err = collect.FetchCoinbaseDailyCandles(ctx, client, "BTC-USD", dailyStart, now)
	}()
	go func() {
		defer wg.Done()
		ethRows, ethErr = collect.FetchCoinbaseDailyCandles(ctx, client, "ETH-USD", dailyStart, now)
	}()
	go func() {
		defer wg.Done()
		solRows, solErr = collect.FetchCoinbaseDailyCandles(ctx, client, "SOL-USD", dailyStart, now)
	}()
	go func() {
		defer wg.Done()
		gb, gbErr = collect.FetchCoinbase6hCandles(ctx, client, "BTC-USD", g0, now)
	}()
	go func() {
		defer wg.Done()
		ge, geErr = collect.FetchCoinbase6hCandles(ctx, client, "ETH-USD", g0, now)
	}()
	wg.Wait()
	// Non-fatal daily equities/macro refresh when ~/piquant-data/equities is present (its own files, not the state).
	if eqDir := trend.DefaultEquitiesDir(); eqDir != "" {
		if info, serr := os.Stat(eqDir); serr == nil && info.IsDir() {
			rctx, rcancel := context.WithTimeout(ctx, 15*time.Second)
			if added, rerr := collect.RefreshEquitiesCSVs(rctx, client, eqDir, trend.MacroEquityTickers); rerr != nil {
				fmt.Fprintln(os.Stderr, "[TREND] refresh equities:", rerr)
			} else if added > 0 {
				fmt.Printf("[TREND] refreshed %d daily macro/equities bar(s) in %s\n", added, eqDir)
			}
			rcancel()
		}
	}
	return trendFetch{now, rows, ethRows, solRows, gb, ge, err, ethErr, solErr, gbErr, geErr}
}

// applyTrend steps and saves the ledger from one fetch. Caller holds trendMu when the emergency watch runs.
func applyTrend(f trendFetch, st *trend.State, path string, trendCache *trendcache.TrendCache) (*trend.State, error) {
	now, rows, ethRows, solRows, gb, ge := f.now, f.rows, f.ethRows, f.solRows, f.gb, f.ge
	err, ethErr, solErr, gbErr, geErr := f.err, f.ethErr, f.solErr, f.gbErr, f.geErr
	if err != nil {
		return st, fmt.Errorf("fetch daily candles: %w", err)
	}
	pre, post := splitDays(rows, now)
	if st == nil {
		st = trend.NewState(prereg6Date)
	}
	st.Seed(pre) // idempotent; also picks up the registration day once its candle completes
	n := st.Advance(post)
	// PREREG11 pair variant: ETH sleeve, stepped after the BTC day it shares.
	if ethErr == nil {
		epre, epost := splitDays(ethRows, now)
		st.SeedETH(epre)
		st.AdvanceETH(epost)
		// PREREG16 D2 needs SMA200: extend both histories backwards (no ledger is touched).
		st.Backfill(append(pre, post...), append(epre, epost...))
	}
	// PREREG51/56/57 tri-asset sleeve: SOL daily candles fetched and stepped after BTC and ETH.
	if solErr == nil {
		spre, spost := splitDays(solRows, now)
		st.SeedSOL(spre)
		st.AdvanceSOL(spost)
		st.BackfillSOL(append(spre, spost...))
	} else {
		fmt.Fprintln(os.Stderr, "[TREND] fetch SOL daily candles:", solErr)
	}
	// PREREG30 E4: four clocks on 6-hour bars. A failed fetch is retried on the next pass; bars are never skipped.
	if gbErr == nil && geErr == nil {
		if k := st.AdvanceGrid(gridBars(gb, now), gridBars(ge, now), newsMarks(filepath.Dir(filepath.Dir(path)))...); k > 0 {
			fmt.Printf("[TREND] four-clock ledger advanced %d six-hour bar(s)\n", k)
		}
	} else {
		fmt.Fprintln(os.Stderr, "[TREND] fetch 6h candles:", gbErr, geErr)
	}
	// Label pending regime gate observations with forward returns (30-day horizon)
	trend.RegimeMetrics.LabelPending(st.History, st.ETHHistory, st.SOLHistory, 30)
	if err := trend.RegimeMetrics.Save(regimeMetricsPath(path)); err != nil {
		return st, err
	}
	if err := st.Save(path); err != nil {
		return st, err
	}
	trendCache.InvalidateTrend()
	fmt.Printf("[TREND] %s advanced %d day(s), last %s (eth last %s, sol last %s)\n", now.Format(time.RFC3339), n, st.LastDate, st.ETHLast, st.SOLLast)
	if ethErr != nil {
		return st, fmt.Errorf("fetch ETH daily candles: %w", ethErr)
	}
	return st, nil
}

// gridBars keeps completed 6-hour candles.
// newsMarks reads the engine's scored headline cache (<dataDir>/macro/news_cache.json) for PREREG88. No network;
// no cache means no headlines, so the news score is 0.
func newsMarks(dataDir string) []trend.NewsMark {
	return newsMarksAt(dataDir, time.Now().UTC())
}

// newsMarksAt is newsMarks with an explicit now (tests). Headlines dated more than 5 minutes in our
// future are dropped, matching the macro evaluate-side skew guard: a Pi clock that jumped backwards
// must not let cached future headlines score the grid.
func newsMarksAt(dataDir string, now time.Time) []trend.NewsMark {
	items := macro.NewNewsPipeline(dataDir, "").GetRecentNews(0)
	out := make([]trend.NewsMark, 0, len(items))
	for _, it := range items {
		if it.Timestamp.After(now.Add(5 * time.Minute)) {
			continue
		}
		out = append(out, trend.NewsMark{T: it.Timestamp.Unix(), Score: it.SentimentScore, SellOff: it.MassiveSellOff})
	}
	return out
}

func gridBars(rows []collect.CandleRow, now time.Time) []trend.Bar {
	var out []trend.Bar
	last := newestCandle(rows)
	for _, r := range rows {
		if !time.Unix(r.T, 0).Add(6*time.Hour).After(now) && r.T+6*3600 <= last {
			out = append(out, trend.Bar{T: r.T, Close: r.Close})
		}
	}
	return out
}

// newestCandle is the exchange's newest candle start. A candle counts as closed only once the exchange has started
// the next one, so a Pi clock that runs fast after boot (no RTC) can never save a half-finished bar for good.
func newestCandle(rows []collect.CandleRow) int64 {
	var last int64
	for _, r := range rows {
		last = max(last, r.T)
	}
	return last
}

// splitDays keeps completed daily candles and splits them at the registration date (seed vs forward days).
func splitDays(rows []collect.CandleRow, now time.Time) (pre, post []trend.Day) {
	last := newestCandle(rows)
	for _, r := range rows {
		if time.Unix(r.T, 0).Add(24*time.Hour).After(now) || r.T+86400 > last {
			continue // today's candle is not complete
		}
		d := trend.Day{
			Date:  time.Unix(r.T, 0).UTC().Format("2006-01-02"),
			Close: r.Close,
			Open:  r.Open,
			High:  r.High,
			Low:   r.Low,
		}
		if d.Date <= prereg6Date {
			pre = append(pre, d)
		} else {
			post = append(post, d)
		}
	}
	return pre, post
}

// runTrendCore keeps the 2x/1x trend ledger current and pushes the daily regime into the engine's trend gate,
// hourly, inside the dryrun process (no extra service). Errors are logged and retried.
func runTrendCore(ctx context.Context, dir string, gate *paper.TrendGate) {
	client := execution.NewOptimizedHTTPClient(20 * time.Second)
	path := filepath.Join(dir, "trend_state.json")
	trendCache := trendcache.NewTrendCache()
	var st *trend.State
	if merr := trend.RegimeMetrics.Load(regimeMetricsPath(path)); merr != nil {
		fmt.Fprintln(os.Stderr, "[TREND] load regime metrics:", merr)
	}
	for {
		// An unreadable file is left alone (runEmergencyWatch alerts): saving would replace the forward record.
		trendMu.Lock() // the emergency watch writes the same file
		_, err := trend.Load(path)
		trendMu.Unlock()
		if err == nil {
			f := fetchTrend(ctx, client) // network outside the lock, so the emergency watch never waits on it
			trendMu.Lock()
			var fresh *trend.State
			if fresh, err = trend.Load(path); err == nil {
				if fresh != nil {
					st = fresh // pick up manual edits such as `piquant trend --reset`
				}
				st, err = applyTrend(f, st, path, trendCache)
			}
			trendMu.Unlock()
		}
		if err != nil {
			fmt.Fprintln(os.Stderr, "[TREND]", err)
		}
		if gate != nil && st != nil {
			if up, c, m, ok := st.Regime(50); ok {
				// Age the regime from its last candle's close, so the gate's 48 h limit applies to the data, not to
				// this hour's fetch: a fetch that succeeds but returns old candles must not look fresh.
				now := time.Now()
				asOf := now
				if d, perr := time.Parse("2006-01-02", st.History[len(st.History)-1].Date); perr == nil &&
					d.Add(24*time.Hour).Before(now) {
					asOf = d.Add(24 * time.Hour)
				}
				if err == nil || gate.Snapshot(now).Regime == "UNKNOWN" { // offline: keep the saved regime, still aged
					gate.Set(up, c, m, asOf)
				}
			}
		}
		select {
		case <-ctx.Done():
			return
		case <-time.After(time.Hour):
		}
	}
}

func printTrend(st *trend.State) error {
	b, err := json.MarshalIndent(st.Score(time.Now()), "", " ")
	if err != nil {
		return err
	}
	fmt.Println(string(b))
	return nil
}

func printTrendWithBlend(ctx context.Context, st *trend.State, carryDir, dtb3Path string, probePing bool) error {
	var cs *carry.State
	if loaded, err := carry.Load(filepath.Join(carryDir, "carry_state.json")); err == nil {
		cs = loaded
	}
	rates, _ := trend.LoadDTB3Rates(dtb3Path)
	var planPtr *execution.PingExecutionPlan
	if probePing {
		venues := execution.ProbeEndpoints(ctx, execution.DefaultEndpoints, 2, 3*time.Second)
		p := execution.PlanForLatency(venues, time.Now().UTC())
		planPtr = &p
	}
	var blends []trend.BlendSummary
	if bs, ok := trend.ComputeS36Blend(st, cs, rates, "S36_safe_qd_spot_1x", "S36_qd_carry_blend_spot", planPtr); ok {
		blends = append(blends, bs)
	}
	if bf, ok := trend.ComputeS36Blend(st, cs, rates, "S36_safe_qd_fut_1x", "S36_qd_carry_blend_fut", planPtr); ok {
		blends = append(blends, bf)
	}
	q42Blends := trend.ComputeQ42Blends(st, cs, rates, planPtr)
	q44Blends := trend.ComputeQ44Blends(st, cs, rates, planPtr)
	q51Blends := trend.ComputeQ51Blends(st, cs, rates, planPtr)
	q56Blends := trend.ComputeQ56Blends(st, cs, rates, planPtr)
	q57Blends := trend.ComputeQ57Blends(st, cs, rates, planPtr)
	payload := struct {
		Scorecard []trend.Summary      `json:"scorecard"`
		S36Blend  []trend.BlendSummary `json:"s36_qd_carry_blend,omitempty"`
		Q42Blends []trend.BlendSummary `json:"q42_expected_dd_blends,omitempty"`
		Q44Blends []trend.BlendSummary `json:"q44_vol_harvester_blends,omitempty"`
		Q51Blends []trend.BlendSummary `json:"q51_volparity_blends,omitempty"`
		Q56Blends []trend.BlendSummary `json:"q56_quantum_fast_blends,omitempty"`
		Q57Blends []trend.BlendSummary `json:"q57_hrp_hurst_blends,omitempty"`
	}{
		Scorecard: st.Score(time.Now()),
		S36Blend:  blends,
		Q42Blends: q42Blends,
		Q44Blends: q44Blends,
		Q51Blends: q51Blends,
		Q56Blends: q56Blends,
		Q57Blends: q57Blends,
	}
	b, err := json.MarshalIndent(payload, "", " ")
	if err != nil {
		return err
	}
	fmt.Println(string(b))
	return nil
}

func regimeMetricsPath(trendStatePath string) string {
	return filepath.Join(filepath.Dir(trendStatePath), "regime_metrics.json")
}

func printRegimeMetrics(st *trend.State, metricsPath string) error {
	if err := trend.RegimeMetrics.Load(metricsPath); err != nil {
		return err
	}
	// Trigger labeling of pending observations using 30-day forward returns
	trend.RegimeMetrics.LabelPending(st.History, st.ETHHistory, st.SOLHistory, 30)
	if err := trend.RegimeMetrics.Save(metricsPath); err != nil {
		return err
	}
	snap := trend.RegimeMetrics.Snapshot()
	fmt.Println(snap.String())
	return nil
}
