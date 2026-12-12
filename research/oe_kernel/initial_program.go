// OpenEvolve target: the byte-level kernels of internal/marketdata/fast_json.go that every Binance.US frame on the
// Pi's live feed goes through: parseFastFloat (80 calls per depth20 frame), parseFastUint/Int, unwrapCombinedStream
// and skipJSONValue (together 93% of a real frame's parse time on 2026-12-12). Only the EVOLVE-BLOCK is used;
// evaluator.py splices it into a temp copy of the package. It may use only fast_json.go's imports
// (bytes, strconv, strings, sync).
package marketdata

// EVOLVE-BLOCK-START
// parseFastFloat converts ASCII numeric bytes into a float64 with 0 allocations.
func parseFastFloat(b []byte) (float64, bool) {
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
			val /= pow10[-exp10]
		} else {
			val *= pow10[exp10]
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

var pow10 = [...]float64{1e0, 1e1, 1e2, 1e3, 1e4, 1e5, 1e6, 1e7, 1e8, 1e9, 1e10, 1e11, 1e12, 1e13, 1e14, 1e15, 1e16,
	1e17, 1e18, 1e19, 1e20, 1e21, 1e22}

// parseFastUint parses an unsigned integer from ASCII bytes with 0 allocations.
func parseFastUint(b []byte) (uint64, bool) {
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

// parseFastInt parses a signed integer from ASCII bytes with 0 allocations.
func parseFastInt(b []byte) (int64, bool) {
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
	u, ok := parseFastUint(b)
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

// unwrapCombinedStream strips Binance combined stream envelope {"stream":"...","data":{...}}
// and returns the stream name slice and data slice without heap allocations.
func unwrapCombinedStream(payload []byte) (stream []byte, data []byte) {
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

func skipJSONValue(data []byte, i int) int {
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

// EVOLVE-BLOCK-END
