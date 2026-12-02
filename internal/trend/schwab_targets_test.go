package trend

import "testing"

func TestSchwabTargetsFromFullFundKeepsSOL(t *testing.T) {
	full := FullFundSummary{CryptoBTCPortPct: 20, CryptoETHPortPct: 10, CryptoSOLPortPct: 5, IdleSGOVPct: 15}
	got := SchwabTargetsFromFullFund(full)
	if len(got) != 4 || got[2].Symbol != "BSOL" || got[2].TargetPct != 5 || got[3].Symbol != "SGOV" {
		t.Fatalf("expected IBIT, ETHA, BSOL, SGOV: %+v", got)
	}
	full.CryptoSOLPortPct = 0
	for _, s := range SchwabTargetsFromFullFund(full) {
		if s.Symbol == "BSOL" {
			t.Fatalf("no SOL held must give no BSOL: %+v", s)
		}
	}
}
