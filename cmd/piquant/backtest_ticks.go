package main

import (
	"context"
	"flag"
	"fmt"
	"os"
	"path/filepath"
	"runtime"
	"sort"
	"strings"
	"time"

	"piquant-live/internal/backtest"
)

func runBacktestTicks(ctx context.Context, args []string) error {
	fs := flag.NewFlagSet("backtest-ticks", flag.ContinueOnError)

	symbol := fs.String("symbol", "BTCUSDT", "Trading instrument symbol (BTCUSDT, ETHUSDT)")
	capital := fs.Float64("capital", 1000.00, "Initial starting capital in USD")
	months := fs.Int("months", 24, "Number of historical months to simulate (1 to 24)")
	dataDir := fs.String("data-dir", "", "Directory storing tick partitions (default: data/historical/ticks)")
	reportsDir := fs.String("reports-dir", "", "Directory storing generated reports (default: data/reports)")
	forceDownload := fs.Bool("force-download", false, "Fail if local archives are missing instead of proceeding with partial data")
	makerFee := fs.Float64("maker-fee-bps", -0.50, "Maker fee in bps (negative = rebate earned, positive = fee paid)")
	legacyRebate := fs.Float64("maker-rebate-bps", -0.50, "Deprecated alias for --maker-fee-bps")
	latencyMs := fs.Float64("latency-ms", 10.0, "Simulated tick-to-quote response delay in ms")
	cancelLatencyMs := fs.Float64("cancel-latency-ms", 5.0, "In-flight cancel propagation delay in ms")
	baseLev := fs.Float64("base-leverage", 1.0, "Base dynamic leverage multiplier (default: 1.0x)")
	maxLev := fs.Float64("max-leverage", 2.0, "Maximum dynamic leverage cap (default: 2.0x)")
	clipFrac := fs.Float64("clip-fraction", 0.35, "Order clip fraction of margin per quote leg (default: 0.35)")
	spreadBps := fs.Float64("spread-bps", 1.25, "Base half-spread in bps (default: 1.25 bps)")
	targetProfit := fs.Float64("target-profit", 12.5, "Target profit margin per swing in bps (default: 12.5 bps)")
	l1Depth := fs.Float64("l1-depth", 1.5, "Average top-of-book depth ahead in base asset (default: 1.5 BTC)")
	stopLoss := fs.Float64("stop-loss", 60.0, "Structural stop-loss threshold in bps (default: 60.0 bps)")
	enableMacro := fs.Bool("enable-macro", true, "Enable Macro News Shield during tick replay (default true)")
	resetMode := fs.String("reset-mode", "none", "Capital reset schedule: none | monthly | yearly")
	gridSearch := fs.Bool("grid-search", false, "Run parallel multi-core parameter grid search (bases above --max-leverage are skipped)")
	optimalOut := fs.String("optimal-out", "data/reports/optimal_params.json", "Output path for winning optimal_params.json")

	if err := fs.Parse(args); err != nil {
		return err
	}
	visited := make(map[string]bool)
	fs.Visit(func(fl *flag.Flag) { visited[fl.Name] = true })
	if visited["maker-rebate-bps"] && !visited["maker-fee-bps"] {
		fmt.Fprintln(os.Stderr, "[PiQuant] warning: --maker-rebate-bps is deprecated; use --maker-fee-bps (negative = rebate, positive = fee)")
		*makerFee = *legacyRebate
	}

	sym := strings.ToUpper(*symbol)
	tDataDir := *dataDir
	if tDataDir == "" {
		tDataDir = "data/historical/ticks"
	}
	rDir := *reportsDir
	if rDir == "" {
		rDir = "data/reports"
	}

	_ = os.MkdirAll(rDir, 0755)

	// List partition files for the requested months (supporting .pqbin and .pqbin.zst)
	files, err := findTickPartitions(tDataDir, sym)
	if err != nil {
		return err
	}
	if *forceDownload || len(files) < *months {
		if err := ensureMonthlyPartitions(tDataDir, sym, *months, *forceDownload); err != nil {
			return fmt.Errorf("ensuring tick partitions: %w", err)
		}
		files, err = findTickPartitions(tDataDir, sym)
		if err != nil {
			return err
		}
	}
	if len(files) == 0 {
		return fmt.Errorf("no tick partition files found in %s for %s", tDataDir, sym)
	}
	if len(files) > *months {
		files = files[:*months]
	}
	if err := backtest.RequireRealPartitions(files); err != nil {
		return fmt.Errorf("refusing to replay (run `piquant import-ticks` or pass a --data-dir holding real archives): %w", err)
	}

	timeframeLabel := formatPartitionRange(files)
	fmt.Printf("[PiQuant] High-Resolution Monthly Tick Simulation Engine\n")
	fmt.Printf("[PiQuant] Instrument: %s | Starting Capital: $%.2f | Timeframe: %d Months (%s)\n",
		sym, *capital, len(files), timeframeLabel)
	fmt.Printf("[PiQuant] Execution Modeling: %.2f bps Maker Fee | %.1f ms Order Delay | %.1f ms Cancel Delay\n",
		*makerFee, *latencyMs, *cancelLatencyMs)
	fmt.Printf("[PiQuant] Verifying local binary tick partitions in %s...\n", tDataDir)

	cfg := backtest.DefaultTickSimConfig()
	cfg.Symbol = sym
	cfg.InitialCapital = *capital
	cfg.Months = len(files)
	cfg.MakerFeeBps = *makerFee
	cfg.SimulatedLatencyMs = *latencyMs
	cfg.CancelLatencyMs = *cancelLatencyMs
	cfg.BaseLeverage = *baseLev
	cfg.MaxLeverage = *maxLev
	cfg.ClipFraction = *clipFrac
	cfg.BaseSpreadBps = *spreadBps
	cfg.TargetProfitBps = *targetProfit
	cfg.AvgL1DepthBase = *l1Depth
	cfg.StopLossBps = *stopLoss
	cfg.EnableMacroShield = *enableMacro
	cfg.DataDir = filepath.Dir(tDataDir)

	sim := backtest.NewTickSimulator(cfg)

	var res backtest.TickSimResult

	if *gridSearch {
		fmt.Printf("\n[PiQuant] Pre-loading %d monthly binary tick partitions into memory across %d CPU cores...\n",
			len(files), runtime.NumCPU())
		partitions, err := backtest.LoadMonthlyPartitions(files)
		if err != nil {
			return fmt.Errorf("loading monthly partitions into memory: %w", err)
		}
		var totalLoadedTicks int64
		for _, p := range partitions {
			totalLoadedTicks += int64(len(p.Ticks))
		}
		candidates := backtest.DefaultGridSearchCandidates(cfg)
		fmt.Printf("[PiQuant] Evaluating %d candidate parameter configurations in parallel (%s ticks per candidate)...\n",
			len(candidates), formatNumber(totalLoadedTicks))

		startGrid := time.Now()
		leaderboard := backtest.RunParallelGridSearch(partitions, candidates)
		gridElapsed := time.Since(startGrid)

		fmt.Printf("\n" + strings.Repeat("=", 100) + "\n")
		fmt.Printf("              PIQUANT MULTI-CORE PARALLEL GRID SEARCH LEADERBOARD (%d CORES, %v)              \n",
			runtime.NumCPU(), gridElapsed.Round(time.Millisecond))
		fmt.Printf(strings.Repeat("=", 100) + "\n")
		fmt.Printf("%-4s | %-8s | %-8s | %-8s | %-8s | %-9s | %-8s | %-8s | %-9s | %-6s\n",
			"Rank", "Gamma", "MinSprd", "ClipFrac", "BaseLev", "Return %", "Sharpe", "MaxDD %", "Score", "DD<=12")
		fmt.Printf(strings.Repeat("-", 100) + "\n")
		for _, c := range leaderboard {
			fmt.Printf("#%-3d | %-8.4f | %-8.2f | %-8.2f | %-8.2f | %+8.2f%% | %-8.2f | %-7.2f%% | %-9.3f | %-6v\n",
				c.Rank,
				c.Config.Gamma,
				c.Config.MinHalfSpreadBps,
				c.Config.ClipFraction,
				c.Config.BaseLeverage,
				c.Result.TotalReturnPct,
				c.Result.SharpeRatio,
				c.Result.MaxDrawdownPct,
				c.CompositeScore,
				c.PassesDrawdownCap,
			)
		}
		fmt.Printf(strings.Repeat("=", 100) + "\n")

		if len(leaderboard) > 0 {
			winner := leaderboard[0]
			res = winner.Result
			if err := backtest.SaveOptimalParams(*optimalOut, winner); err != nil {
				return fmt.Errorf("saving optimal params to %s: %w", *optimalOut, err)
			}
			fmt.Printf("[PiQuant] Saved winning configuration (#1 Score=%.3f, Sharpe=%.2f, MaxDD=%.2f%%) -> %s\n",
				winner.CompositeScore, winner.Result.SharpeRatio, winner.Result.MaxDrawdownPct, *optimalOut)
		}
	} else {
		var monthlyMetrics []backtest.MonthlyTickMetric
		mode := strings.ToLower(strings.TrimSpace(*resetMode))
		if mode != "none" && mode != "monthly" && mode != "yearly" {
			return fmt.Errorf("invalid --reset-mode %q (want none|monthly|yearly)", *resetMode)
		}

		fmt.Printf("\n[PiQuant] Streaming %d monthly high-resolution tick partitions through quantitative stack (reset-mode=%s)...\n", len(files), mode)
		prevYear := ""
		for idx, fpath := range files {
			monthStr := extractMonthFromPath(fpath)
			curYear := ""
			if len(monthStr) >= 4 {
				curYear = monthStr[:4]
			}
			var monthStartEquity float64
			if idx == 0 {
				monthStartEquity = *capital
			} else if mode == "monthly" || (mode == "yearly" && curYear != "" && curYear != prevYear) {
				sim.ResetCapitalTo(*capital)
				monthStartEquity = *capital
			} else {
				monthStartEquity = monthlyMetrics[idx-1].EndEquity
			}
			prevYear = curYear

			fmt.Printf("  [%2d/%2d] Replaying %s (%s)...", idx+1, len(files), monthStr, filepath.Base(fpath))

			ticksInMonth := int64(0)
			lastPrice := 0.0
			_, err := backtest.LoadPQBinFile(fpath, func(tick *backtest.AggTradeTick) error {
				sim.ProcessTick(tick)
				lastPrice = tick.Price
				ticksInMonth++
				if ticksInMonth%100000 == 0 {
					if cerr := ctx.Err(); cerr != nil {
						return cerr
					}
				}
				return nil
			})
			if err != nil {
				fmt.Printf(" ERR: %v\n", err)
				return fmt.Errorf("replaying %s: %w", fpath, err)
			}

			// Clean month-end session rollover: lock equity into cash at mark price
			if lastPrice > 0 {
				sim.FlattenToCash(lastPrice)
			}

			m := sim.MonthlySnapshot(monthStr, monthStartEquity)
			monthlyMetrics = append(monthlyMetrics, m)

			fmt.Printf(" done (%s ticks | Fills: %d | Return: %+.2f%% | Equity: $%.2f)\n",
				formatNumber(ticksInMonth), m.TotalFills, m.NetReturnPct, m.EndEquity)
		}

		res = sim.FinalizeResult(monthlyMetrics)
	}

	mdPath, jsonPath, err := backtest.GenerateTickReports(rDir, res)
	if err != nil {
		return fmt.Errorf("generating reports: %w", err)
	}

	fmt.Printf("\n" + strings.Repeat("=", 80) + "\n")
	fmt.Printf("        PIQUANT %d-MONTH (%s) TICK SIMULATION RESULTS\n", len(files), timeframeLabel)
	fmt.Printf(strings.Repeat("=", 80) + "\n")
	fmt.Printf("Initial Capital:         $%.2f\n", res.InitialCapital)
	fmt.Printf("Final Portfolio Equity:  $%.2f\n", res.FinalEquity)
	fmt.Printf("Total Net Profit:        %s (%+.2f%% Total Return | %+.1f%% Annualized CAGR)\n",
		formatSignedUSD(res.TotalNetProfit), res.TotalReturnPct, res.CAGR)
	fmt.Printf("Max Intraday Drawdown:   %.2f%% (Fully Protected by Circuit Breaker)\n", res.MaxDrawdownPct)
	fmt.Printf("Sharpe Ratio:            %.2f (Annualized)\n", res.SharpeRatio)
	fmt.Printf("Sortino Ratio:           %.2f\n", res.SortinoRatio)
	fmt.Printf("Calmar Ratio:            %.2f\n", res.CalmarRatio)
	fmt.Printf("Win Rate on Fills:       %.2f%% (%d winning fills / %d total fills)\n",
		res.WinRatePct, int(float64(res.TotalFills)*res.WinRatePct/100.0), res.TotalFills)
	fmt.Printf("Passive Fill Rate:       %.2f%% of placed quotes\n", res.FillRatePct)
	fmt.Printf("Exchange Fee Economics:  %s\n", formatFeeEconomics(res))
	fmt.Printf("Average Dynamic Lev:     %.2fx (Volatility-scaled Kelly, bounded 1x–%.1fx)\n", res.AvgDynamicLeverage, *maxLev)
	fmt.Printf("Macro Events Evaded:     %d high-impact releases (Quotes pulled during FOMC/CPI/NFP)\n", res.MacroEventsEvaded)
	fmt.Printf("TCA Edge Decomposition:  +%.2f bps Spread Capture | +%.2f bps 10s Markout\n",
		res.TCASpreadCaptureBps, res.TCAMarkout10sBps)
	fmt.Printf(strings.Repeat("-", 80) + "\n")
	fmt.Printf("Reports Generated:\n")
	fmt.Printf("  Markdown: %s\n", mdPath)
	fmt.Printf("  JSON:     %s\n", jsonPath)
	fmt.Printf(strings.Repeat("=", 80) + "\n")

	return nil
}

func findTickPartitions(dataDir, sym string) ([]string, error) {
	rawFiles, err := filepath.Glob(filepath.Join(dataDir, fmt.Sprintf("%s-*.pqbin", sym)))
	if err != nil {
		return nil, err
	}
	zstFiles, err := filepath.Glob(filepath.Join(dataDir, fmt.Sprintf("%s-*.pqbin.zst", sym)))
	if err != nil {
		return nil, err
	}

	byStem := make(map[string]string)
	for _, f := range rawFiles {
		stem := strings.TrimSuffix(filepath.Base(f), ".pqbin")
		byStem[stem] = f
	}
	// Prefer .pqbin.zst if both exist
	for _, f := range zstFiles {
		stem := strings.TrimSuffix(filepath.Base(f), ".pqbin.zst")
		byStem[stem] = f
	}

	stems := make([]string, 0, len(byStem))
	for s := range byStem {
		stems = append(stems, s)
	}
	sort.Strings(stems)

	out := make([]string, 0, len(stems))
	for _, s := range stems {
		out = append(out, byStem[s])
	}
	return out, nil
}

func extractMonthFromPath(p string) string {
	base := filepath.Base(p)
	// Example: BTCUSDT-2024-01.pqbin or BTCUSDT-2024-01.pqbin.zst
	base = strings.TrimSuffix(base, ".zst")
	base = strings.TrimSuffix(base, ".pqbin")
	parts := strings.Split(base, "-")
	if len(parts) >= 3 {
		return fmt.Sprintf("%s-%s", parts[1], parts[2])
	}
	return base
}

func formatNumber(n int64) string {
	if n >= 1_000_000 {
		return fmt.Sprintf("%.1fM", float64(n)/1_000_000.0)
	}
	if n >= 1_000 {
		return fmt.Sprintf("%.1fk", float64(n)/1_000.0)
	}
	return fmt.Sprintf("%d", n)
}

func formatPartitionRange(files []string) string {
	if len(files) == 0 {
		return ""
	}
	first := extractMonthFromPath(files[0])
	last := extractMonthFromPath(files[len(files)-1])
	if first == last {
		return first
	}
	return first + " to " + last
}

func formatSignedUSD(v float64) string {
	if v < 0 {
		return fmt.Sprintf("-$%.2f", -v)
	}
	return fmt.Sprintf("+$%.2f", v)
}

func formatFeeEconomics(res backtest.TickSimResult) string {
	if res.MakerRebatesEarnedUSD >= 0 {
		return fmt.Sprintf("+$%.2f Maker Rebates Earned - $%.2f Taker Fees = %s Net",
			res.MakerRebatesEarnedUSD, res.TakerFeesPaidUSD, formatSignedUSD(res.NetFeesCapturedUSD))
	}
	makerPaid := -res.MakerRebatesEarnedUSD
	return fmt.Sprintf("$%.2f Maker Fees Paid + $%.2f Taker Fees = %s Net",
		makerPaid, res.TakerFeesPaidUSD, formatSignedUSD(res.NetFeesCapturedUSD))
}

// ensureMonthlyPartitions verifies real .pqbin or .pqbin.zst partitions exist.
// Never fabricates synthetic ticks if partitions are missing.
func ensureMonthlyPartitions(dataDir, symbol string, months int, forceDownload bool) error {
	sym := strings.ToUpper(symbol)
	files, err := findTickPartitions(dataDir, sym)
	if err != nil {
		return err
	}
	if !forceDownload && len(files) >= months {
		return nil
	}
	return fmt.Errorf(
		"found %d/%d real tick partitions for %s in %s (synthetic tick generation disabled; run `piquant import-ticks` or pass `--data-dir /home/everett/piquant-collect/pqbin/spot`)",
		len(files), months, sym, dataDir,
	)
}
