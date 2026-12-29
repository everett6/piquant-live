package marketdata

import (
	"encoding/json"
	"math"
	"testing"
	"time"
)

var (
	rawDepthPayload = []byte(`{"lastUpdateId":24785532057,"bids":[["67250.10","0.450"],["67250.00","1.200"],["67249.50","0.850"],["67249.00","2.100"],["67248.50","0.320"]],"asks":[["67250.20","1.200"],["67250.50","0.750"],["67251.00","3.400"],["67251.50","0.150"],["67252.00","1.800"]]}`)

	combinedDepthPayload = []byte(`{"stream":"btcusdt@depth20@100ms","data":{"lastUpdateId":24785532057,"bids":[["67250.10","0.450"],["67250.00","1.200"]],"asks":[["67250.20","1.200"],["67250.50","0.750"]]}}`)

	diffDepthPayload = []byte(`{"e":"depthUpdate","E":1672531199000,"s":"BTCUSDT","U":24785532000,"u":24785532057,"pu":24785531999,"b":[["67250.10","0.450"]],"a":[["67250.20","1.200"]]}`)

	rawTradePayload = []byte(`{"e":"trade","E":1672531199000,"s":"BTCUSDT","t":1234567,"p":"67250.10","q":"0.050","T":1672531198990,"m":true,"M":true}`)

	combinedTradePayload = []byte(`{"stream":"btcusdt@trade","data":{"e":"trade","E":1672531199000,"s":"BTCUSDT","t":1234567,"p":"67250.10","q":"0.050","T":1672531198990,"m":false,"M":true}}`)
)

func TestFastParseDepth20_Raw(t *testing.T) {
	var delta OrderBookDelta
	ok := FastParseDepth20(rawDepthPayload, &delta)
	if !ok {
		t.Fatalf("FastParseDepth20 raw failed")
	}
	if delta.u != 24785532057 {
		t.Errorf("expected u=24785532057, got %d", delta.u)
	}
	if len(delta.Bids) != 5 || len(delta.Asks) != 5 {
		t.Fatalf("expected 5 bids and 5 asks, got %d bids and %d asks", len(delta.Bids), len(delta.Asks))
	}
	if delta.Bids[0].Price != 67250.10 || delta.Bids[0].Size != 0.450 {
		t.Errorf("unexpected top bid: %+v", delta.Bids[0])
	}
	if delta.Asks[0].Price != 67250.20 || delta.Asks[0].Size != 1.200 {
		t.Errorf("unexpected top ask: %+v", delta.Asks[0])
	}
}

func TestFastParseDepth20_Combined(t *testing.T) {
	var delta OrderBookDelta
	ok := FastParseDepth20(combinedDepthPayload, &delta)
	if !ok {
		t.Fatalf("FastParseDepth20 combined failed")
	}
	if delta.u != 24785532057 {
		t.Errorf("expected u=24785532057, got %d", delta.u)
	}
	if len(delta.Bids) != 2 || len(delta.Asks) != 2 {
		t.Fatalf("expected 2 bids and 2 asks, got %d and %d", len(delta.Bids), len(delta.Asks))
	}
}

func TestFastParseDepth20_Diff(t *testing.T) {
	var delta OrderBookDelta
	ok := FastParseDepth20(diffDepthPayload, &delta)
	if !ok {
		t.Fatalf("FastParseDepth20 diff failed")
	}
	if delta.U != 24785532000 || delta.u != 24785532057 || delta.pu != 24785531999 {
		t.Errorf("unexpected update IDs: U=%d u=%d pu=%d", delta.U, delta.u, delta.pu)
	}
	if len(delta.Bids) != 1 || delta.Bids[0].Price != 67250.10 {
		t.Errorf("unexpected bids: %+v", delta.Bids)
	}
}

func TestFastParseTrade_Raw(t *testing.T) {
	var (
		symbol       string
		price        float64
		qty          float64
		tradeTime    int64
		isBuyerMaker bool
	)
	ok := FastParseTrade(rawTradePayload, &symbol, &price, &qty, &tradeTime, &isBuyerMaker)
	if !ok {
		t.Fatalf("FastParseTrade raw failed")
	}
	if symbol != "BTCUSDT" {
		t.Errorf("expected symbol=BTCUSDT, got %s", symbol)
	}
	if price != 67250.10 {
		t.Errorf("expected price=67250.10, got %f", price)
	}
	if qty != 0.050 {
		t.Errorf("expected qty=0.050, got %f", qty)
	}
	if tradeTime != 1672531198990 {
		t.Errorf("expected tradeTime=1672531198990, got %d", tradeTime)
	}
	if !isBuyerMaker {
		t.Errorf("expected isBuyerMaker=true, got %v", isBuyerMaker)
	}
}

func TestFastParseTrade_Combined(t *testing.T) {
	var (
		symbol       string
		price        float64
		qty          float64
		tradeTime    int64
		isBuyerMaker bool
	)
	ok := FastParseTrade(combinedTradePayload, &symbol, &price, &qty, &tradeTime, &isBuyerMaker)
	if !ok {
		t.Fatalf("FastParseTrade combined failed")
	}
	if symbol != "BTCUSDT" {
		t.Errorf("expected symbol=BTCUSDT, got %s", symbol)
	}
	if price != 67250.10 {
		t.Errorf("expected price=67250.10, got %f", price)
	}
	if isBuyerMaker {
		t.Errorf("expected isBuyerMaker=false, got %v", isBuyerMaker)
	}
}

func BenchmarkFastParseDepth20(b *testing.B) {
	var delta OrderBookDelta
	b.ReportAllocs()
	b.ResetTimer()
	for i := 0; i < b.N; i++ {
		if !FastParseDepth20(rawDepthPayload, &delta) {
			b.Fatal("parse failed")
		}
	}
}

func BenchmarkFastParseDepth20_Combined(b *testing.B) {
	var delta OrderBookDelta
	b.ReportAllocs()
	b.ResetTimer()
	for i := 0; i < b.N; i++ {
		if !FastParseDepth20(combinedDepthPayload, &delta) {
			b.Fatal("parse failed")
		}
	}
}

func BenchmarkStdlibJSONDepth20(b *testing.B) {
	type stdDepthPayload struct {
		LastUpdateID uint64     `json:"lastUpdateId"`
		Bids         [][]string `json:"bids"`
		Asks         [][]string `json:"asks"`
	}
	var out stdDepthPayload
	b.ReportAllocs()
	b.ResetTimer()
	for i := 0; i < b.N; i++ {
		if err := json.Unmarshal(rawDepthPayload, &out); err != nil {
			b.Fatal(err)
		}
	}
}

func BenchmarkFastParseTrade(b *testing.B) {
	var (
		symbol       string
		price        float64
		qty          float64
		tradeTime    int64
		isBuyerMaker bool
	)
	b.ReportAllocs()
	b.ResetTimer()
	for i := 0; i < b.N; i++ {
		if !FastParseTrade(rawTradePayload, &symbol, &price, &qty, &tradeTime, &isBuyerMaker) {
			b.Fatal("parse failed")
		}
	}
}

func BenchmarkFastParseTrade_Combined(b *testing.B) {
	var (
		symbol       string
		price        float64
		qty          float64
		tradeTime    int64
		isBuyerMaker bool
	)
	b.ReportAllocs()
	b.ResetTimer()
	for i := 0; i < b.N; i++ {
		if !FastParseTrade(combinedTradePayload, &symbol, &price, &qty, &tradeTime, &isBuyerMaker) {
			b.Fatal("parse failed")
		}
	}
}

func BenchmarkInternDynamicSymbol(b *testing.B) {
	symBytes := []byte("pepeusdt")
	// Warm cache so benchmark measures steady-state cache hit
	_ = internSymbol(symBytes)
	b.ReportAllocs()
	b.ResetTimer()
	for i := 0; i < b.N; i++ {
		if s := internSymbol(symBytes); s != "PEPEUSDT" {
			b.Fatalf("unexpected symbol: %s", s)
		}
	}
}

func BenchmarkInternDynamicSymbol_Parallel(b *testing.B) {
	symBytes := []byte("suiusdt")
	_ = internSymbol(symBytes)
	b.ReportAllocs()
	b.ResetTimer()
	b.RunParallel(func(pb *testing.PB) {
		for pb.Next() {
			if s := internSymbol(symBytes); s != "SUIUSDT" {
				b.Fatalf("unexpected symbol: %s", s)
			}
		}
	})
}

func BenchmarkFastParseTrade_DynamicSymbol(b *testing.B) {
	payload := []byte(`{"e":"trade","E":1672531199000,"s":"PEPEUSDT","t":1234567,"p":"0.00001234","q":"1000000","T":1672531198990,"m":true,"M":true}`)
	var (
		symbol       string
		price        float64
		qty          float64
		tradeTime    int64
		isBuyerMaker bool
	)
	// Warm cache
	_ = FastParseTrade(payload, &symbol, &price, &qty, &tradeTime, &isBuyerMaker)
	b.ReportAllocs()
	b.ResetTimer()
	for i := 0; i < b.N; i++ {
		if !FastParseTrade(payload, &symbol, &price, &qty, &tradeTime, &isBuyerMaker) {
			b.Fatal("parse failed")
		}
	}
}

func BenchmarkStdlibJSONTrade(b *testing.B) {
	type stdTradePayload struct {
		Symbol    string `json:"s"`
		Price     string `json:"p"`
		Quantity  string `json:"q"`
		TradeTime int64  `json:"T"`
		IsBuyerMM bool   `json:"m"`
	}
	var out stdTradePayload
	b.ReportAllocs()
	b.ResetTimer()
	for i := 0; i < b.N; i++ {
		if err := json.Unmarshal(rawTradePayload, &out); err != nil {
			b.Fatal(err)
		}
	}
}

func TestHole44_ParseFastFloatInvalidStrings(t *testing.T) {
	invalidInputs := [][]byte{
		[]byte(""),
		[]byte("null"),
		[]byte("NaN"),
		[]byte("Infinity"),
		[]byte("+Inf"),
		[]byte("abc"),
		[]byte("."),
		[]byte("123.45xyz"),
		[]byte("1e99999999"),
		[]byte("-"),
		[]byte("+"),
		[]byte("\"abc\""),
	}

	for _, in := range invalidInputs {
		v, ok := ParseFastFloat(in)
		if ok {
			t.Fatalf("ParseFastFloat(%q) expected ok=false, got v=%v ok=true", string(in), v)
		}
	}

	// Valid inputs should still parse accurately
	validInputs := map[string]float64{
		"0":        0.0,
		"123":      123.0,
		"123.45":   123.45,
		"-45.67":   -45.67,
		"1e-3":     0.001,
		"\"99.5\"": 99.5,
	}
	for s, expected := range validInputs {
		v, ok := ParseFastFloat([]byte(s))
		if !ok {
			t.Fatalf("ParseFastFloat(%q) failed unexpectedly", s)
		}
		if math.Abs(v-expected) > 1e-6 {
			t.Fatalf("ParseFastFloat(%q) expected %v, got %v", s, expected, v)
		}
	}
}

// A cut or malformed depth frame must be rejected, not spin the feed reader forever.
func TestFastParseDepth20RejectsUnclosedLevelsWithoutHanging(t *testing.T) {
	done := make(chan struct{})
	go func() {
		defer close(done)
		var d OrderBookDelta
		for _, m := range []string{`{"bids":[["1","1"]}`, `{"asks":[["100","1"]}`, `{"b":[["1","1"]}`, `{"bids":[}`, `{"bids":[1}`} {
			if FastParseDepth20([]byte(m), &d) {
				t.Errorf("%s accepted", m)
			}
		}
	}()
	select {
	case <-done:
	case <-time.After(2 * time.Second):
		t.Fatal("parser hung on a malformed depth frame")
	}
}

func TestFastParseTradeRejectsNonFinitePriceAndQty(t *testing.T) {
	cases := []struct {
		name    string
		payload string
	}{
		{"inf price", `{"s":"BTCUSDT","p":"Inf","q":"1.0","T":1}`},
		{"neg inf price", `{"s":"BTCUSDT","p":"-Inf","q":"1.0","T":1}`},
		{"overflow price", `{"s":"BTCUSDT","p":"2e308","q":"1.0","T":1}`},
		{"nan price", `{"s":"BTCUSDT","p":"NaN","q":"1.0","T":1}`},
		{"inf qty", `{"s":"BTCUSDT","p":"100.0","q":"Inf","T":1}`},
		{"overflow qty", `{"s":"BTCUSDT","p":"100.0","q":"2e308","T":1}`},
		{"nan qty", `{"s":"BTCUSDT","p":"100.0","q":"NaN","T":1}`},
		{"zero qty", `{"s":"BTCUSDT","p":"100.0","q":"0","T":1}`},
		{"neg qty", `{"s":"BTCUSDT","p":"100.0","q":"-1.0","T":1}`},
	}
	for _, tc := range cases {
		var sym string
		var p, q float64
		var ts int64
		var m bool
		if FastParseTrade([]byte(tc.payload), &sym, &p, &q, &ts, &m) {
			t.Errorf("%s: expected rejection, got ok=true (p=%v q=%v)", tc.name, p, q)
		}
	}

	// Ensure omitting "q" still works
	var sym string
	var p, q float64
	var ts int64
	var m bool
	if !FastParseTrade([]byte(`{"s":"BTCUSDT","p":"100.5","T":1}`), &sym, &p, &q, &ts, &m) {
		t.Fatalf("expected trade without q to be accepted")
	}
	if p != 100.5 {
		t.Fatalf("expected price 100.5, got %v", p)
	}
}

func TestFastParseDepth20SkipsInvalidLevels(t *testing.T) {
	payload := []byte(`{"lastUpdateId":42,"bids":[["0","1"],["-5","1"],["NaN","1"],["Inf","1"],["2e308","1"],["100","-1"],["100","NaN"],["100","Inf"],["100","0"],["99.5","2.5"]],"asks":[["0","1"],["-10","1"],["NaN","1"],["Inf","1"],["101","-0.5"],["101","2e308"],["101.5","0"],["102.0","3.0"]]}`)
	var delta OrderBookDelta
	if !FastParseDepth20(payload, &delta) {
		t.Fatalf("FastParseDepth20 failed unexpectedly")
	}
	if len(delta.Bids) != 2 || delta.Bids[0] != (PriceLevel{Price: 100, Size: 0}) || delta.Bids[1] != (PriceLevel{Price: 99.5, Size: 2.5}) {
		t.Fatalf("unexpected bids: %+v", delta.Bids)
	}
	if len(delta.Asks) != 2 || delta.Asks[0] != (PriceLevel{Price: 101.5, Size: 0}) || delta.Asks[1] != (PriceLevel{Price: 102.0, Size: 3.0}) {
		t.Fatalf("unexpected asks: %+v", delta.Asks)
	}
}

func TestInternDynamicSymbolCache(t *testing.T) {
	cases := []struct {
		in   string
		want string
	}{
		{"pepeusdt", "PEPEUSDT"},
		{"PEPEUSDT", "PEPEUSDT"},
		{"PePeUsDt", "PEPEUSDT"},
		{`"suiusdt"`, "SUIUSDT"},
		{"", ""},
		{"éther", "ÉTHER"}, // non-ASCII falls back to strings.ToUpper
	}
	for _, tc := range cases {
		if got := internSymbol([]byte(tc.in)); got != tc.want {
			t.Errorf("internSymbol(%q) = %q, want %q", tc.in, got, tc.want)
		}
		// Second call should hit fast cache for ASCII inputs and still match.
		if got := internSymbol([]byte(tc.in)); got != tc.want {
			t.Errorf("internSymbol(%q) [cached] = %q, want %q", tc.in, got, tc.want)
		}
	}
}
