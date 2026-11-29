package main

import (
	"flag"
	"testing"

	"piquant-live/internal/paper"
)

func TestMonthlyTargetValidation(t *testing.T) {
	parse := func(args ...string) (*dryRunFlags, error) {
		fs := flag.NewFlagSet("dry-run", flag.ContinueOnError)
		f := addDryRunFlags(fs)
		if err := fs.Parse(args); err != nil {
			return nil, err
		}
		return f, validateDryRunFlags(f)
	}

	if _, err := parse("--monthly-target", "0"); err != nil {
		t.Fatalf("expected --monthly-target 0 to be valid, got: %v", err)
	}
	if _, err := parse("--monthly-target", "7.0"); err != nil {
		t.Fatalf("expected --monthly-target 7.0 to be valid, got: %v", err)
	}
	if _, err := parse("--monthly-target", "-1"); err == nil {
		t.Fatal("expected --monthly-target -1 to be rejected")
	}
}

func TestApplyLeverageOverridesAfterRegionProfile(t *testing.T) {
	cfg := paper.DefaultDryRunConfig(t.TempDir())
	if err := paper.ApplyRegionProfile(&cfg, paper.RegionUSFutures); err != nil {
		t.Fatal(err)
	}
	f := &dryRunFlags{baseLev: 1.0, maxLev: 2.0}
	setFlags := map[string]bool{"base-leverage": true, "max-leverage": true}
	applyLeverageOverrides(&cfg, paper.RegionUSFutures, f, setFlags)
	if cfg.BaseLeverage != 1.0 || cfg.MaxLeverage != 2.0 {
		t.Fatalf("expected user overrides 1.0/2.0 on us-futures, got %v/%v", cfg.BaseLeverage, cfg.MaxLeverage)
	}

	// Over-limit request on a fresh us-futures config clamps to region max (USFuturesMaxLeverage=5.0)
	cfg2 := paper.DefaultDryRunConfig(t.TempDir())
	if err := paper.ApplyRegionProfile(&cfg2, paper.RegionUSFutures); err != nil {
		t.Fatal(err)
	}
	f2 := &dryRunFlags{baseLev: 6.0, maxLev: 8.0}
	applyLeverageOverrides(&cfg2, paper.RegionUSFutures, f2, setFlags)
	if cfg2.MaxLeverage != paper.USFuturesMaxLeverage || cfg2.BaseLeverage != paper.USFuturesMaxLeverage {
		t.Fatalf("expected clamping to USFuturesMaxLeverage=%v, got %v/%v", paper.USFuturesMaxLeverage, cfg2.BaseLeverage, cfg2.MaxLeverage)
	}

	// RegionUS always keeps 1.0x and SpotOnly=true
	usCfg := paper.DefaultDryRunConfig(t.TempDir())
	if err := paper.ApplyRegionProfile(&usCfg, paper.RegionUS); err != nil {
		t.Fatal(err)
	}
	applyLeverageOverrides(&usCfg, paper.RegionUS, f2, setFlags)
	if usCfg.BaseLeverage != 1.0 || usCfg.MaxLeverage != 1.0 || !usCfg.SpotOnly {
		t.Fatalf("RegionUS must remain 1.0x SpotOnly, got %v/%v spot=%v", usCfg.BaseLeverage, usCfg.MaxLeverage, usCfg.SpotOnly)
	}
}
