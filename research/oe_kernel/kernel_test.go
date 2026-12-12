package marketdata

// Copied by research/oe_kernel/evaluator.py into the candidate package: a candidate must give today's parser's
// exact answer (value bits and ok) on every input, allocate nothing on prices and sizes, and is timed on a real
// Binance.US depth20 frame (20 levels of 8-decimal strings in the combined-stream envelope).

import (
	"bytes"
	"fmt"
	"math"
	"math/rand"
	"strconv"
	"strings"
	"testing"
)

// Today's kernels, renamed with a ref prefix, to compare candidates with.
// refParseFastFloat converts ASCII numeric bytes into a float64 with 0 allocations.
func refParseFastFloat(b []byte) (float64, bool) {
	if len(b) >= 2 && b[0] == '"' && b[len(b)-1] == '"' {
		b = b[1 : len(b)-1]
	}
	for len(b) > 0 && (b[0] == ' ' || b[0] == '\t' || b[0] == '\r' || b[0] == '\n') {
		b = b[1:]
	}
	for len(b) > 0 && (b[len(b)-1] == ' ' || b[len(b)-1] == '\t' || b[len(b)-1] == '\r' || b[len(b)-1] == '\n') {
		b = b[:len(b)-1]
	}
	if len(b) == 0 {
		return 0, false
	}

	negative := false
	if b[0] == '-' {
		negative = true
		b = b[1:]
	} else if b[0] == '+' {
		b = b[1:]
	}
	if len(b) == 0 {
		return 0, false
	}

	num := b
	hasDigits := false
	var mant uint64 // all digits, decimal point removed
	sig := 0        // significant digits held in mant
	fracDigits := 0
	i := 0
	digit := func(c byte) {
		if sig > 0 || c != '0' {
			sig++
		}
		if sig <= 19 {
			mant = mant*10 + uint64(c-'0')
		}
		hasDigits = true
	}
	for i < len(b) && b[i] >= '0' && b[i] <= '9' {
		digit(b[i])
		i++
	}
	if i < len(b) && b[i] == '.' {
		i++
		for i < len(b) && b[i] >= '0' && b[i] <= '9' {
			digit(b[i])
			fracDigits++
			i++
		}
	}
	if !hasDigits {
		return 0, false
	}

	var exp int
	if i < len(b) && (b[i] == 'e' || b[i] == 'E') {
		i++
		expNeg := false
		if i < len(b) && (b[i] == '-' || b[i] == '+') {
			expNeg = b[i] == '-'
			i++
		}
		expDigits := false
		for i < len(b) && b[i] >= '0' && b[i] <= '9' {
			if exp < 10000 { // far beyond float64 range already; stop before the int can wrap
				exp = exp*10 + int(b[i]-'0')
			}
			i++
			expDigits = true
		}
		if !expDigits {
			return 0, false
		}
		if expNeg {
			exp = -exp
		}
		if exp < -324 || exp > 308 {
			return 0, false
		}
	}
	if i < len(b) {
		return 0, false
	}

	// A mantissa below 2^53 and a power of ten up to 10^22 are both exact float64s, so one multiply or divide is
	// correctly rounded (Clinger's fast path). Anything longer goes to strconv.
	var val float64
	exp10 := exp - fracDigits
	switch {
	case sig <= 19 && mant < 1<<53 && exp10 >= -22 && exp10 <= 22:
		val = float64(mant)
		if exp10 < 0 {
			val /= refPow10[-exp10]
		} else {
			val *= refPow10[exp10]
		}
	default:
		var err error
		if val, err = strconv.ParseFloat(string(num), 64); err != nil {
			return 0, false
		}
	}
	if negative {
		val = -val
	}
	return val, true
}

var refPow10 = [...]float64{1e0, 1e1, 1e2, 1e3, 1e4, 1e5, 1e6, 1e7, 1e8, 1e9, 1e10, 1e11, 1e12, 1e13, 1e14, 1e15, 1e16,
	1e17, 1e18, 1e19, 1e20, 1e21, 1e22}

// refParseFastUint parses an unsigned integer from ASCII bytes with 0 allocations.
func refParseFastUint(b []byte) (uint64, bool) {
	if len(b) >= 2 && b[0] == '"' && b[len(b)-1] == '"' {
		b = b[1 : len(b)-1]
	}
	for len(b) > 0 && (b[0] == ' ' || b[0] == '\t' || b[0] == '\r' || b[0] == '\n') {
		b = b[1:]
	}
	for len(b) > 0 && (b[len(b)-1] == ' ' || b[len(b)-1] == '\t' || b[len(b)-1] == '\r' || b[len(b)-1] == '\n') {
		b = b[:len(b)-1]
	}
	if len(b) == 0 {
		return 0, false
	}
	var val uint64
	for _, c := range b {
		if c < '0' || c > '9' {
			return 0, false
		}
		d := uint64(c - '0')
		if val > (1<<64-1-d)/10 {
			return 0, false // would overflow
		}
		val = val*10 + d
	}
	return val, true
}

// refParseFastInt parses a signed integer from ASCII bytes with 0 allocations.
func refParseFastInt(b []byte) (int64, bool) {
	if len(b) >= 2 && b[0] == '"' && b[len(b)-1] == '"' {
		b = b[1 : len(b)-1]
	}
	for len(b) > 0 && (b[0] == ' ' || b[0] == '\t' || b[0] == '\r' || b[0] == '\n') {
		b = b[1:]
	}
	for len(b) > 0 && (b[len(b)-1] == ' ' || b[len(b)-1] == '\t' || b[len(b)-1] == '\r' || b[len(b)-1] == '\n') {
		b = b[:len(b)-1]
	}
	if len(b) == 0 {
		return 0, false
	}
	neg := false
	if b[0] == '-' {
		neg = true
		b = b[1:]
	} else if b[0] == '+' {
		b = b[1:]
	}
	u, ok := refParseFastUint(b)
	if !ok {
		return 0, false
	}
	if u > 1<<63-1 {
		return 0, false // outside int64 (MinInt64 itself never appears in a feed)
	}
	if neg {
		return -int64(u), true
	}
	return int64(u), true
}

// refUnwrapCombinedStream strips Binance combined stream envelope {"stream":"...","data":{...}}
// and returns the stream name slice and data slice without heap allocations.
func refUnwrapCombinedStream(payload []byte) (stream []byte, data []byte) {
	dataKey := []byte(`"data"`)
	dataIdx := bytes.Index(payload, dataKey)
	if dataIdx < 0 {
		return nil, payload
	}

	streamKey := []byte(`"stream"`)
	streamIdx := bytes.Index(payload, streamKey)
	if streamIdx >= 0 {
		colonIdx := bytes.IndexByte(payload[streamIdx+len(streamKey):], ':')
		if colonIdx >= 0 {
			start := streamIdx + len(streamKey) + colonIdx + 1
			for start < len(payload) && payload[start] <= ' ' {
				start++
			}
			if start < len(payload) && payload[start] == '"' {
				start++
				end := start
				for end < len(payload) && payload[end] != '"' {
					end++
				}
				if end < len(payload) {
					stream = payload[start:end]
				}
			}
		}
	}

	colonIdx := bytes.IndexByte(payload[dataIdx+len(dataKey):], ':')
	if colonIdx < 0 {
		return stream, payload
	}
	start := dataIdx + len(dataKey) + colonIdx + 1
	for start < len(payload) && payload[start] <= ' ' {
		start++
	}
	if start >= len(payload) {
		return stream, payload
	}

	if payload[start] == '{' || payload[start] == '[' {
		openChar := payload[start]
		closeChar := byte('}')
		if openChar == '[' {
			closeChar = ']'
		}
		depth := 0
		inStr := false
		for i := start; i < len(payload); i++ {
			c := payload[i]
			if inStr {
				if c == '\\' {
					i++
					continue
				}
				if c == '"' {
					inStr = false
				}
			} else {
				if c == '"' {
					inStr = true
				} else if c == openChar {
					depth++
				} else if c == closeChar {
					depth--
					if depth == 0 {
						data = payload[start : i+1]
						return stream, data
					}
				}
			}
		}
	}

	return stream, payload[start:]
}

func refSkipJSONValue(data []byte, i int) int {
	for i < len(data) && data[i] <= ' ' {
		i++
	}
	if i >= len(data) {
		return i
	}
	switch data[i] {
	case '"':
		i++
		for i < len(data) {
			if data[i] == '\\' {
				i += 2
				continue
			}
			if data[i] == '"' {
				i++
				break
			}
			i++
		}
		return i
	case '{':
		depth := 1
		i++
		inStr := false
		for i < len(data) && depth > 0 {
			c := data[i]
			if inStr {
				if c == '\\' {
					i += 2
					continue
				}
				if c == '"' {
					inStr = false
				}
			} else {
				if c == '"' {
					inStr = true
				} else if c == '{' {
					depth++
				} else if c == '}' {
					depth--
				}
			}
			i++
		}
		return i
	case '[':
		depth := 1
		i++
		inStr := false
		for i < len(data) && depth > 0 {
			c := data[i]
			if inStr {
				if c == '\\' {
					i += 2
					continue
				}
				if c == '"' {
					inStr = false
				}
			} else {
				if c == '"' {
					inStr = true
				} else if c == '[' {
					depth++
				} else if c == ']' {
					depth--
				}
			}
			i++
		}
		return i
	default:
		for i < len(data) && data[i] != ',' && data[i] != '}' && data[i] != ']' && data[i] > ' ' {
			i++
		}
		return i
	}
}

func TestEvolvedFloatMatchesTodaysParser(t *testing.T) {
	check := func(s string) {
		g, gok := parseFastFloat([]byte(s))
		w, wok := refParseFastFloat([]byte(s))
		if gok != wok || (gok && math.Float64bits(g) != math.Float64bits(w)) {
			t.Fatalf("%q: got %v %v, today's parser %v %v", s, g, gok, w, wok)
		}
	}
	forms := func(s string) {
		for _, f := range []string{s, `"` + s + `"`, " " + s + "\t", "\r\n" + s + " ", "+" + s, "-" + s, `"-` + s + `"`,
			"--" + s, "+-" + s, s + ".", s + "e", s + "e+3", s + "E-7", s + "x", `"` + s, s + `"`} {
			check(f)
		}
	}
	for _, s := range []string{"", `""`, `"`, " ", "\t", "+", "-", ".", "0", "00", "0.0", ".0", "0.", "1e400", "1e-400",
		"4.9e-324", "5e-324", "2.2250738585072014e-308", "1.7976931348623157e308", "1.7976931348623159e308", "0e0",
		"1E5", "1e05", "1e+05", "9007199254740992", "9007199254740993", "18446744073709551615", "18446744073709551616",
		"1234567890123456789", "12345678901234567890", "0.0000000000000000000001", "1e22", "1e23", "123456789e-22",
		"47896.19000000", "0.00253000", "1 2", "1,5", "0x1p3", "NaN", "inf", "\x00", "١٢٣"} {
		forms(s)
	}
	rng := rand.New(rand.NewSource(7))
	for i := 0; i < 200000; i++ {
		var s string
		switch i % 6 {
		case 0:
			s = strconv.FormatFloat(rng.ExpFloat64()*60000, 'f', 8, 64) // Binance prices and sizes
		case 1:
			s = strconv.FormatFloat(rng.ExpFloat64()*60000, 'f', rng.Intn(14), 64)
		case 2:
			s = fmt.Sprintf("%d.%d", rng.Uint64()>>uint(rng.Intn(64)), rng.Uint64()>>uint(rng.Intn(64)))
		case 3:
			s = strconv.FormatFloat(math.Exp(rng.NormFloat64()*40), 'g', -1, 64)
		case 4:
			d := strconv.FormatUint(rng.Uint64(), 10)
			s = strings.Repeat("0", rng.Intn(25)) + d[:1+rng.Intn(len(d))] + "." + strings.Repeat("9", rng.Intn(25))
		case 5:
			s = fmt.Sprintf("%de%d", rng.Intn(1000000), rng.Intn(700)-350)
		}
		check(s)
		if i%10 == 0 {
			forms(s)
		}
	}
}

func TestEvolvedIntegersMatchTodaysParser(t *testing.T) {
	rng := rand.New(rand.NewSource(8))
	check := func(s string) {
		u, uok := parseFastUint([]byte(s))
		ru, ruok := refParseFastUint([]byte(s))
		i, iok := parseFastInt([]byte(s))
		ri, riok := refParseFastInt([]byte(s))
		if u != ru || uok != ruok || i != ri || iok != riok {
			t.Fatalf("%q: uint %v %v (today %v %v), int %v %v (today %v %v)", s, u, uok, ru, ruok, i, iok, ri, riok)
		}
	}
	for _, s := range []string{"", "-", "+", "0", "-0", "+0", "007", "18446744073709551615", "18446744073709551616",
		"9223372036854775807", "9223372036854775808", "-9223372036854775808", "-9223372036854775809", "1.0", "1e3",
		` 12`, `"12"`, "12 ", "1_000", "٣"} {
		check(s)
	}
	for i := 0; i < 100000; i++ {
		s := strconv.FormatUint(rng.Uint64()>>uint(rng.Intn(64)), 10)
		switch i % 4 {
		case 1:
			s = "-" + s
		case 2:
			s = s + string("0123456789x. "[rng.Intn(13)])
		case 3:
			s = s[:rng.Intn(len(s)+1)]
		}
		check(s)
	}
}

// frames: real-shaped payloads plus every prefix and random single-byte edits of them.
func kernelFrames() [][]byte {
	base := [][]byte{realDepthFrame,
		[]byte(`{"stream":"btcusdt@trade","data":{"e":"trade","E":1797097508517,"s":"BTCUSDT","t":1350745,"p":"47896.19000000","q":"0.00253000","T":1797097508516,"m":true,"M":true}}`),
		[]byte(`{"lastUpdateId":3600504024,"bids":[["47896.19000000","0.00253000"]],"asks":[["47896.52000000","0.00022000"]]}`),
		[]byte(`{"stream" : "a\"b" , "data" : [1,{"x":"]}"},[2]] }`),
		[]byte(`{"data":{"s":"x\\","n":{"m":[{"k":"}"}]}},"stream":"late"}`),
		[]byte(` { "data" :"str", "stream":"s"}`)}
	out := append([][]byte{}, base...)
	rng := rand.New(rand.NewSource(9))
	for _, p := range base {
		for cut := 0; cut < len(p); cut += 1 + len(p)/400 {
			out = append(out, p[:cut])
		}
		for k := 0; k < 300; k++ {
			q := append([]byte{}, p...)
			q[rng.Intn(len(q))] = "\"{}[]:, a1\\\x00"[rng.Intn(12)]
			out = append(out, q)
		}
	}
	return out
}

func TestEvolvedJSONScannersMatchToday(t *testing.T) {
	for _, p := range kernelFrames() {
		s, d := unwrapCombinedStream(p)
		rs, rd := refUnwrapCombinedStream(p)
		if string(s) != string(rs) || string(d) != string(rd) || (s == nil) != (rs == nil) {
			t.Fatalf("unwrap %q: got (%q, %q) today (%q, %q)", p, s, d, rs, rd)
		}
		for i := 0; i <= len(p); i++ {
			if g, w := skipJSONValue(p, i), refSkipJSONValue(p, i); g != w {
				t.Fatalf("skipJSONValue(%q, %d) = %d, today %d", p, i, g, w)
			}
		}
	}
}

func TestEvolvedFloatAllocatesNothing(t *testing.T) {
	for _, s := range []string{"47896.19000000", "0.00253000", "-12.5", "1e5"} {
		b := []byte(s)
		if n := testing.AllocsPerRun(200, func() { _, _ = parseFastFloat(b) }); n != 0 {
			t.Fatalf("%q: %v allocations", s, n)
		}
	}
	var d OrderBookDelta
	if n := testing.AllocsPerRun(200, func() { FastParseDepth20(realDepthFrame, &d) }); n != 0 {
		t.Fatalf("depth20 frame: %v allocations", n)
	}
}

var realDepthFrame = func() []byte {
	px := []float64{47896.19, 47896.18, 47896.03, 47893.24, 47893.07, 47892.4, 47891.11, 47890, 47889.52, 47888.8}
	sz := []float64{0.00253, 0.04525, 0.00022, 0.02046, 0.0931, 0.13715, 0.04667, 0.04543, 0.0931, 0.12465}
	side := func(sign float64) string {
		lv := make([]string, 20)
		for k := range lv {
			lv[k] = fmt.Sprintf(`["%.8f","%.8f"]`, px[k%10]+sign*(0.33+float64(k/10)*7.5+float64(k%10)*0.05), sz[(k*3)%10])
		}
		return strings.Join(lv, ",")
	}
	return []byte(`{"stream":"btcusdt@depth20@100ms","data":{"lastUpdateId":3600504024,"bids":[` + side(-1) +
		`],"asks":[` + side(1) + `]}}`)
}()

func TestRealDepthFrameParses(t *testing.T) {
	var d OrderBookDelta
	if !FastParseDepth20(realDepthFrame, &d) {
		t.Fatal("real depth20 frame did not parse")
	}
}

func BenchmarkRealDepth20(b *testing.B) {
	var d OrderBookDelta
	for i := 0; i < b.N; i++ {
		if !FastParseDepth20(realDepthFrame, &d) {
			b.Fatal("parse failed")
		}
	}
}

// FuzzEvolvedKernelsMatchToday runs on its seeds in every evaluation; the install check runs it with -fuzz on
// inputs the evolution never saw.
func FuzzEvolvedKernelsMatchToday(f *testing.F) {
	f.Add([]byte("47896.19000000"), 3)
	f.Add([]byte(`" -1.5e-3"`), 0)
	f.Add(realDepthFrame, 40)
	f.Fuzz(func(t *testing.T, b []byte, i int) {
		g, gok := parseFastFloat(b)
		w, wok := refParseFastFloat(b)
		u, uok := parseFastUint(b)
		ru, ruok := refParseFastUint(b)
		n, nok := parseFastInt(b)
		rn, rnok := refParseFastInt(b)
		if gok != wok || (gok && math.Float64bits(g) != math.Float64bits(w)) || u != ru || uok != ruok || n != rn || nok != rnok {
			t.Fatalf("%q: numbers differ from today's parser", b)
		}
		s, d := unwrapCombinedStream(b)
		rs, rd := refUnwrapCombinedStream(b)
		if !bytes.Equal(s, rs) || !bytes.Equal(d, rd) || (s == nil) != (rs == nil) {
			t.Fatalf("%q: unwrap differs from today's", b)
		}
		i = int(uint(i) % uint(len(b)+1))
		if skipJSONValue(b, i) != refSkipJSONValue(b, i) {
			t.Fatalf("%q at %d: skip differs from today's", b, i)
		}
	})
}
