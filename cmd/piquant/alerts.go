package main

import (
	"context"
	"flag"
	"fmt"
	"log"
	"os"
	"path/filepath"
	"strings"
	"time"

	"piquant-live/internal/alert"
	"piquant-live/internal/macro"
	"piquant-live/internal/paper"
	"piquant-live/internal/trend"
)

func addAlertFlag(fs *flag.FlagSet) *string {
	return fs.String("alert-env", alert.DefaultEnvPath(), "env file with the Gmail alert settings (missing = log only)")
}

// feedStale decides whether the market feed needs an alert: no event for 5 minutes, or none at all 10 minutes
// after start.
func feedStale(lastNs int64, started, now time.Time) (bool, string) {
	if lastNs <= 0 {
		if now.Sub(started) > 10*time.Minute {
			return true, "no market data received since start " + started.UTC().Format(time.RFC3339)
		}
		return false, ""
	}
	age := now.Sub(time.Unix(0, lastNs))
	if age > 5*time.Minute {
		return true, fmt.Sprintf("last market event %s ago", age.Round(time.Second))
	}
	return false, ""
}

// dailySummary is the body of the daily email.
func dailySummary(st paper.DryRunState, scores []trend.Summary, now time.Time) string {
	var b strings.Builder
	dd := 0.0
	if st.PeakEquity > 0 {
		dd = (1 - st.Equity/st.PeakEquity) * 100
	}
	fmt.Fprintf(&b, "Daily summary %s (paper money only)\n\nEngine: equity $%.2f, peak $%.2f, drop from peak %.1f%%, "+
		"halted %v, fills %d\n", now.UTC().Format("2006-01-02"), st.Equity, st.PeakEquity, dd, st.CircuitHalted,
		st.TotalTrades)
	if st.CircuitHalted {
		fmt.Fprintf(&b, "Halt reason: %s\n", st.CircuitHaltReason)
	}
	if len(scores) > 0 {
		b.WriteString("\nTrend ledgers (equity 1.00 = start):\n")
		for _, s := range scores {
			fmt.Fprintf(&b, "  %-26s equity %.4f  max drop %.1f%%  position %.2f", s.Name, s.Equity, s.MaxDD*100,
				s.CurrentPos)
			if s.Killed {
				b.WriteString("  KILLED")
			}
			b.WriteString("\n")
		}
	}
	return b.String()
}

// setKillHook registers the alert callback before starting watchEngine or DryRunEngine.
func setKillHook(al *alert.Alerter) {
	paper.KillHook = func(kl paper.KillLock) {
		al.Send("kill", "KILL SWITCH: engine halted and locked", fmt.Sprintf(
			"Reason: %s\nTrigger: %s\nAt: %s\nEquity $%.2f, peak $%.2f\n\nThe engine stays halted until you run "+
				"'piquant unlock' with the service stopped.", kl.Reason, kl.Trigger, kl.At.Format(time.RFC3339),
			kl.Equity, kl.PeakEquity))
	}
}

// watchEngine sends feed-stall alerts and, at 01:15 UTC, a summary of the day that closed.
func watchEngine(ctx context.Context, eng *paper.DryRunEngine, al *alert.Alerter, trendDir string) {
	started := time.Now()
	lastDaily := ""
	var quietSince time.Time // last market event before a stall; zero while the feed is fine
	t := time.NewTicker(time.Minute)
	defer t.Stop()
	for {
		select {
		case <-ctx.Done():
			return
		case <-t.C:
		}
		now := time.Now().UTC()
		_, _, _, _, _, _, lastNs := eng.StreamStats()
		if stale, why := feedStale(lastNs, started, now); stale {
			if quietSince.IsZero() {
				quietSince = started
				if lastNs > 0 {
					quietSince = time.Unix(0, lastNs)
				}
			}
			al.Send("feed", "Market feed stalled", why+"\n\nPositions are kept; the engine resumes when data returns.")
		} else if !quietSince.IsZero() {
			log.Printf("[FEED] market data is back after %s without it", now.Sub(quietSince).Round(time.Minute))
			quietSince = time.Time{}
		}
		// One key: a crash brings many headlines, and the hourly cooldown turns them into one email.
		if ns := eng.State().NewsSentiment; ns != nil && ns.SellOff != nil {
			al.Send("selloff", "News sell-off guard: positions sold, buys paused", fmt.Sprintf(
				"Headline: %s\nSource: %s at %s\n\nThe paper engine sold its positions and takes no new buys for %v.\n",
				ns.SellOff.Title, ns.SellOff.Source, ns.SellOff.Timestamp.UTC().Format(time.RFC3339), macro.SellOffWindow))
		}
		// 01:15 UTC: the hourly trend pass has recorded the 00:00 close by then, whenever the engine was started.
		day := now.AddDate(0, 0, -1).Format("2006-01-02") // the day that just closed
		if now.Hour() == 1 && now.Minute() >= 15 && day != lastDaily {
			lastDaily = day
			var scores []trend.Summary
			if trendDir != "" {
				if ts, err := trend.Load(filepath.Join(trendDir, "trend_state.json")); err == nil && ts != nil {
					scores = ts.Score(now)
				}
			}
			al.Send("daily-"+day, "Daily summary "+day, dailySummary(eng.State(), scores, now.AddDate(0, 0, -1)))
		}
	}
}

// runAlertTest sends one test email synchronously: piquant alert-test [--alert-env path].
func runAlertTest(args []string) error {
	fs := flag.NewFlagSet("alert-test", flag.ContinueOnError)
	env := addAlertFlag(fs)
	if err := fs.Parse(args); err != nil {
		return err
	}
	host, _ := os.Hostname()
	al := alert.New(*env, host)
	if err := al.SendNow("Test alert", "If you can read this, PiQuant email alerts work on "+host+"."); err != nil {
		return fmt.Errorf("test email failed: %w", err)
	}
	fmt.Println("Test email sent.")
	return nil
}
