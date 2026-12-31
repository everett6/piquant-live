package collect

import (
	"bytes"
	"context"
	"encoding/binary"
	"encoding/json"
	"fmt"
	"net"
	"os"
	"path/filepath"
	"testing"
	"time"
)

func newTestRecorder(t *testing.T) *TickRecorder {
	t.Helper()
	r, err := NewTickRecorder(TickConfig{Dir: t.TempDir(), Products: []string{"BTC-USD"}, Depth: 2, MinFreeGB: 0.001})
	if err != nil {
		t.Fatal(err)
	}
	return r
}

func TestTopN(t *testing.T) {
	lv := map[float64]float64{100: 1, 101: 2, 99: 3, 102: 4, 98: 5}
	b := topN(lv, 3, true)
	a := topN(lv, 3, false)
	if len(b) != 3 || b[0][0] != 102 || b[1][0] != 101 || b[2][0] != 100 {
		t.Fatalf("bids %v", b)
	}
	if len(a) != 3 || a[0][0] != 98 || a[1][0] != 99 || a[2] != [2]float64{100, 1} {
		t.Fatalf("asks %v", a)
	}
	if got := topN(map[float64]float64{1: 1}, 3, true); len(got) != 1 {
		t.Fatalf("short book %v", got)
	}
}

func TestBookSnapshotAndUpdates(t *testing.T) {
	r := newTestRecorder(t)
	now := time.Unix(1700000000, 0)
	// updates before a snapshot are ignored
	_ = r.HandleMessage([]byte(`{"type":"l2update","product_id":"BTC-USD","changes":[["buy","50","1"]]}`), now)
	_ = r.HandleMessage([]byte(`{"type":"snapshot","product_id":"BTC-USD","bids":[["100.5","1.5"],["100","2"]],"asks":[["101","1"],["102","3"]]}`), now)
	_ = r.HandleMessage([]byte(`{"type":"l2update","product_id":"BTC-USD","changes":[["buy","100.8","0.7"],["sell","101","0"],["sell","101.5","4"]]}`), now)
	b := r.book["BTC-USD"]
	if _, ok := b.bids[50]; ok {
		t.Fatal("pre-snapshot update applied")
	}
	r.snapshotBooks(now)
	r.flush()
	var rows int
	err := ReadRows(filepath.Join(r.cfg.Dir, "book", "BTC-USD", "2023-11-14.jsonl.gz"), func(line []byte) error {
		rows++
		if !bytes.Contains(line, []byte(`"b":[[100.8,0.7],[100.5,1.5]]`)) || !bytes.Contains(line, []byte(`"a":[[101.5,4],[102,3]]`)) ||
			!bytes.Contains(line, []byte(`"upd":3`)) {
			t.Errorf("row %s", line)
		}
		return nil
	})
	if err != nil || rows != 1 {
		t.Fatalf("rows=%d err=%v", rows, err)
	}
	if _, err := os.Stat(filepath.Join(r.cfg.Dir, "ticks_status.json")); err != nil {
		t.Fatal(err)
	}
}

func TestMatchTakerSideAndGaps(t *testing.T) {
	r := newTestRecorder(t)
	now := time.Unix(1700000000, 0) // the messages' own time
	msgs := []string{
		`{"type":"match","product_id":"BTC-USD","trade_id":10,"time":"2023-11-14T22:13:20.5Z","price":"100","size":"0.5","side":"sell"}`,
		`{"type":"match","product_id":"BTC-USD","trade_id":13,"time":"2023-11-14T22:13:21Z","price":"99","size":"1","side":"buy"}`,
		`{"type":"last_match","product_id":"BTC-USD","trade_id":9,"price":"1","size":"1","side":"buy"}`,
		`{"type":"match","product_id":"ETH-USD","trade_id":1,"price":"1","size":"1","side":"buy"}`,
	}
	for _, m := range msgs {
		if err := r.HandleMessage([]byte(m), now); err != nil {
			t.Fatal(err)
		}
	}
	if r.status.Trades["BTC-USD"] != 2 || r.status.TradeGaps["BTC-USD"] != 2 {
		t.Fatalf("status %+v", r.status)
	}
	r.flush()
	var lines [][]byte
	_ = ReadRows(filepath.Join(r.cfg.Dir, "ticks", "BTC-USD", "2023-11-14.jsonl.gz"), func(l []byte) error {
		lines = append(lines, append([]byte(nil), l...))
		return nil
	})
	if len(lines) != 2 || !bytes.Contains(lines[0], []byte(`"t":1700000000500`)) ||
		!bytes.Contains(lines[0], []byte(`"side":"b"`)) || !bytes.Contains(lines[1], []byte(`"side":"s"`)) {
		t.Fatalf("lines %s", lines)
	}
}

func TestLevel2ErrorFallsBackToTrades(t *testing.T) {
	r := newTestRecorder(t)
	err := r.HandleMessage([]byte(`{"type":"error","message":"Failed to subscribe","reason":"level2_batch requires auth"}`), time.Now())
	if err == nil || !r.noLevel {
		t.Fatalf("err=%v noLevel=%v", err, r.noLevel)
	}
}

func TestLevel2LimitErrorKeepsBooks(t *testing.T) {
	r := newTestRecorder(t)
	err := r.HandleMessage([]byte(`{"type":"error","message":"Failed to subscribe","reason":"subscription limit reached for channel: level2_50, id: BTC-USD"}`), time.Now())
	if err == nil || r.noLevel {
		t.Fatalf("a rate limit must reconnect and keep books: err=%v noLevel=%v", err, r.noLevel)
	}
}

func frame(fin bool, op byte, payload []byte) []byte {
	h := op
	if fin {
		h |= 0x80
	}
	out := []byte{h}
	switch n := len(payload); {
	case n <= 125:
		out = append(out, byte(n))
	case n <= 0xFFFF:
		out = append(out, 126, byte(n>>8), byte(n))
	default:
		out = append(out, 127)
		out = binary.BigEndian.AppendUint64(out, uint64(n))
	}
	return append(out, payload...)
}

func TestReadFrameFragmentsAndSizes(t *testing.T) {
	big := bytes.Repeat([]byte("x"), 70000)
	var buf bytes.Buffer
	buf.Write(frame(false, 0x1, []byte("hel")))
	buf.Write(frame(true, 0x0, []byte("lo")))
	buf.Write(frame(true, 0x1, big))
	fin, op, p, err := readFrame(&buf)
	if err != nil || fin || op != 1 || string(p) != "hel" {
		t.Fatal(fin, op, string(p), err)
	}
	fin, op, p, err = readFrame(&buf)
	if err != nil || !fin || op != 0 || string(p) != "lo" {
		t.Fatal(fin, op, string(p), err)
	}
	_, _, p, err = readFrame(&buf)
	if err != nil || len(p) != 70000 {
		t.Fatal(len(p), err)
	}
}

func newMultiRecorder(t *testing.T) *TickRecorder {
	t.Helper()
	r, err := NewTickRecorder(TickConfig{Dir: t.TempDir(), BinanceUS: []string{"BTCUSDT"}, Kraken: []string{"BTC/USD"},
		Depth: 2, MinFreeGB: 0.001})
	if err != nil {
		t.Fatal(err)
	}
	return r
}

func TestBinanceTradeAndDepth(t *testing.T) {
	r := newMultiRecorder(t)
	now := time.Unix(1700000000, 0) // the messages' own time
	msgs := []string{
		`{"stream":"btcusdt@trade","data":{"e":"trade","p":"100.5","q":"0.2","T":1700000000000,"m":true,"M":true,"t":7}}`,
		`{"stream":"btcusdt@trade","data":{"e":"trade","p":"100.6","q":"0.1","T":1700000000100,"m":false,"M":true,"t":9}}`,
		`{"stream":"btcusdt@depth10@1000ms","data":{"bids":[["100.4","1"],["100.3","2"],["100.2","3"]],"asks":[["100.6","1"],["100.7","2"]]}}`,
	}
	for _, m := range msgs {
		if err := r.handleBinance([]byte(m), now); err != nil {
			t.Fatal(err)
		}
	}
	k := "binanceus-BTCUSDT"
	if r.status.Trades[k] != 2 || r.status.TradeGaps[k] != 1 {
		t.Fatalf("status %+v", r.status)
	}
	r.snapshotBooks(time.Unix(1700000000, 0))
	r.flush()
	var trades, books [][]byte
	_ = ReadRows(filepath.Join(r.cfg.Dir, "ticks", k, "2023-11-14.jsonl.gz"), func(l []byte) error {
		trades = append(trades, append([]byte(nil), l...))
		return nil
	})
	_ = ReadRows(filepath.Join(r.cfg.Dir, "book", k, "2023-11-14.jsonl.gz"), func(l []byte) error {
		books = append(books, append([]byte(nil), l...))
		return nil
	})
	if len(trades) != 2 || !bytes.Contains(trades[0], []byte(`"side":"s"`)) || !bytes.Contains(trades[1], []byte(`"side":"b"`)) {
		t.Fatalf("trades %s", trades)
	}
	if len(books) != 1 || !bytes.Contains(books[0], []byte(`"b":[[100.4,1],[100.3,2]]`)) || !bytes.Contains(books[0], []byte(`"upd":1`)) {
		t.Fatalf("books %s", books)
	}
}

func TestKrakenTradeAndBookTruncation(t *testing.T) {
	r := newMultiRecorder(t)
	now := time.Now()
	msgs := []string{
		`{"channel":"trade","type":"update","data":[{"symbol":"BTC/USD","side":"sell","price":100.1,"qty":0.5,"trade_id":11,"timestamp":"2023-11-14T22:13:20Z"},{"symbol":"BTC/USD","side":"buy","price":100.2,"qty":0.1,"trade_id":12,"timestamp":"2023-11-14T22:13:21Z"}]}`,
		`{"channel":"book","type":"snapshot","data":[{"symbol":"BTC/USD","bids":[{"price":100.0,"qty":1},{"price":99.9,"qty":2}],"asks":[{"price":100.2,"qty":1},{"price":100.3,"qty":2}]}]}`,
		// a better bid pushes 99.9 past depth 2 (Kraken does not send its delete); then 100.05 is removed
		`{"channel":"book","type":"update","data":[{"symbol":"BTC/USD","bids":[{"price":100.05,"qty":3}],"asks":[]}]}`,
		`{"channel":"book","type":"update","data":[{"symbol":"BTC/USD","bids":[{"price":100.05,"qty":0},{"price":99.8,"qty":4}],"asks":[]}]}`,
	}
	for _, m := range msgs {
		if err := r.handleKraken([]byte(m), now); err != nil {
			t.Fatal(err)
		}
	}
	k := "kraken-BTC-USD"
	b := r.book[k]
	if _, stale := b.bids[99.9]; stale {
		t.Fatal("level beyond depth was kept")
	}
	top := topN(b.bids, 2, true)
	if len(top) != 2 || top[0][0] != 100.0 || top[1][0] != 99.8 {
		t.Fatalf("bids %v", top)
	}
	if r.status.Trades[k] != 2 {
		t.Fatalf("trades %d", r.status.Trades[k])
	}
	if err := r.handleKraken([]byte(`{"method":"subscribe","success":false,"error":"bad symbol"}`), now); err == nil {
		t.Fatal("subscribe failure ignored")
	}
}

func TestTickRecorderRunWaitsForStreamLoopBeforeFlush(t *testing.T) {
	dir := t.TempDir()
	r, err := NewTickRecorder(TickConfig{
		Dir:        dir,
		Endpoint:   "ws://127.0.0.1:1/ws",
		Products:   []string{"BTC-USD"},
		Depth:      2,
		BookEvery:  50 * time.Millisecond,
		FlushEvery: 50 * time.Millisecond,
		MinFreeGB:  0.001,
	})
	if err != nil {
		t.Fatal(err)
	}
	ctx, cancel := context.WithCancel(context.Background())
	done := make(chan struct{})
	go func() {
		defer close(done)
		r.Run(ctx)
	}()
	time.Sleep(30 * time.Millisecond)
	cancel()
	select {
	case <-done:
	case <-time.After(3 * time.Second):
		t.Fatal("TickRecorder.Run did not exit promptly on cancel")
	}
	if _, err := os.Stat(filepath.Join(dir, "ticks_status.json")); err != nil {
		t.Fatalf("expected ticks_status.json written on final flush: %v", err)
	}
}

func TestDialWSHonorsContextCancelDuringHandshake(t *testing.T) {
	ln, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	defer ln.Close()
	go func() {
		conn, err := ln.Accept()
		if err == nil {
			defer conn.Close()
			time.Sleep(2 * time.Second)
		}
	}()

	ctx, cancel := context.WithTimeout(context.Background(), 40*time.Millisecond)
	defer cancel()
	start := time.Now()
	_, err = dialWS(ctx, "ws://"+ln.Addr().String()+"/ws")
	if err == nil {
		t.Fatal("expected dialWS to fail on cancelled context during handshake")
	}
	if time.Since(start) > time.Second {
		t.Fatalf("dialWS took %v to abort on ctx cancel", time.Since(start))
	}
}

func TestTradesMissedDuringDiskPauseShowAsGap(t *testing.T) {
	r := newTestRecorder(t)
	now := time.Unix(1700000000, 0)
	_ = r.addTrade("BTC-USD", now, 100, 1, "buy", 10)
	r.paused = true // disk below the guard: trades 11..20 are not written
	for id := int64(11); id <= 20; id++ {
		_ = r.addTrade("BTC-USD", now, 100, 1, "buy", id)
	}
	r.paused = false
	_ = r.addTrade("BTC-USD", now, 100, 1, "buy", 21)
	if g := r.status.TradeGaps["BTC-USD"]; g != 10 {
		t.Fatalf("10 unwritten trades must show as a gap of 10, got %d", g)
	}
}

// Replays, bad numbers and bad clocks from a venue must not reach the files or the counters.
func TestRecorderDropsReplaysAndBadValues(t *testing.T) {
	r := newMultiRecorder(t)
	now := time.Unix(1700000000, 0)
	k := "kraken-BTC-USD"
	tr := `{"channel":"trade","type":"%s","data":[{"symbol":"BTC/USD","side":"sell","price":%s,"qty":1,"trade_id":%d,"timestamp":"%s"}]}`
	for _, m := range []string{
		fmt.Sprintf(tr, "update", "100", 10, "2023-11-14T22:13:20Z"),
		fmt.Sprintf(tr, "snapshot", "100", 9, "2023-11-14T22:13:19Z"),                 // replay after subscribe
		fmt.Sprintf(tr, "update", "100", 10, "2023-11-14T22:13:20Z"),                  // same id again
		fmt.Sprintf(tr, "update", "100", 9000000000000000000, "2023-11-14T22:13:21Z"), // corrupt id
		fmt.Sprintf(tr, "update", "-5", 11, "2023-11-14T22:13:21Z"),                   // bad price
		fmt.Sprintf(tr, "update", "101", 12, "1970-01-01T00:00:00Z"),                  // bad clock
	} {
		if err := r.handleKraken([]byte(m), now); err != nil {
			t.Fatal(err)
		}
	}
	if r.status.Trades[k] != 2 || r.status.TradeGaps[k] != 1 {
		t.Fatalf("trades=%d gaps=%d", r.status.Trades[k], r.status.TradeGaps[k])
	}
	if lt := r.status.LastTrade[k]; lt != now.UnixMilli() {
		t.Fatalf("bad clock kept: %d", lt)
	}
	if levels := parseLevels([][2]string{{"NaN", "1"}, {"100", "+Inf"}, {"0", "1"}, {"99", "2"}}); len(levels) != 1 || levels[99] != 2 {
		t.Fatalf("levels %v", levels)
	}
}

// A lost delete leaves bid >= ask; that row must not be written and the next update must restart the stream.
func TestCrossedRecorderBookIsDroppedAndResubscribed(t *testing.T) {
	r := newTestRecorder(t)
	now := time.Unix(1700000000, 0)
	for _, m := range []string{
		`{"type":"snapshot","product_id":"BTC-USD","bids":[["100","1"]],"asks":[["101","1"]]}`,
		`{"type":"l2update","product_id":"BTC-USD","changes":[["buy","102","1"]]}`,
	} {
		if err := r.HandleMessage([]byte(m), now); err != nil {
			t.Fatal(err)
		}
	}
	r.snapshotBooks(now)
	if r.status.BookRows["BTC-USD"] != 0 {
		t.Fatal("crossed row written")
	}
	if err := r.HandleMessage([]byte(`{"type":"l2update","product_id":"BTC-USD","changes":[["sell","103","1"]]}`), now); err == nil {
		t.Fatal("crossed book kept streaming")
	}
	if err := r.HandleMessage([]byte(`{"type":"snapshot","product_id":"BTC-USD","bids":[["100","1"]],"asks":[["101","1"]]}`), now); err != nil {
		t.Fatal(err)
	}
	r.snapshotBooks(now)
	if r.status.BookRows["BTC-USD"] != 1 {
		t.Fatal("fresh snapshot not written")
	}
}

func TestCleaningValidationAndCounters(t *testing.T) {
	r := newTestRecorder(t)
	now := time.Unix(1700000000, 0)
	cb := "BTC-USD"

	// Invalid side strings on Coinbase match and l2update are dropped and counted.
	_ = r.HandleMessage([]byte(`{"type":"match","product_id":"BTC-USD","trade_id":1,"time":"2023-11-14T22:13:20Z","price":"100","size":"1","side":"unknown"}`), now)
	_ = r.HandleMessage([]byte(`{"type":"snapshot","product_id":"BTC-USD","bids":[["100","2"]],"asks":[["101","3"]]}`), now)
	_ = r.HandleMessage([]byte(`{"type":"l2update","product_id":"BTC-USD","changes":[["bid","99","1"],["buy","100","-1"]]}`), now)
	if r.status.Trades[cb] != 0 || r.status.BadTrades[cb] != 1 {
		t.Fatalf("coinbase bad side trade: trades=%d bad=%d", r.status.Trades[cb], r.status.BadTrades[cb])
	}
	if r.status.BadLevels[cb] != 2 {
		t.Fatalf("expected 2 bad levels (bad side + negative size), got %d", r.status.BadLevels[cb])
	}
	if got := r.book[cb].bids[100]; got != 2 {
		t.Fatalf("negative delta size modified/deleted existing level: got %v want 2", got)
	}

	// Crossed full snapshot in setBook is rejected, clears ready, sets crossed, and increments CrossedBooks.
	r.setBook(cb, map[float64]float64{102: 1}, map[float64]float64{101: 1}, false)
	b := r.book[cb]
	if b.ready || !b.crossed || r.status.CrossedBooks[cb] != 1 {
		t.Fatalf("crossed snapshot not rejected: ready=%v crossed=%v count=%d", b.ready, b.crossed, r.status.CrossedBooks[cb])
	}

	// Kraken invalid side, bad price/size/id, replay, corrupt jump, and clamped timestamp counters.
	rm := newMultiRecorder(t)
	kk := "kraken-BTC-USD"
	tr := `{"channel":"trade","type":"update","data":[{"symbol":"BTC/USD","side":"%s","price":%s,"qty":%s,"trade_id":%d,"timestamp":"%s"}]}`
	for _, m := range []string{
		fmt.Sprintf(tr, "bogus", "100", "1", 1, "2023-11-14T22:13:20Z"),
		fmt.Sprintf(tr, "buy", "100", "1", 10, "2023-11-14T22:13:20Z"),
		fmt.Sprintf(tr, "sell", "-5", "1", 11, "2023-11-14T22:13:20Z"),
		fmt.Sprintf(tr, "buy", "100", "0", 12, "2023-11-14T22:13:20Z"),
		fmt.Sprintf(tr, "buy", "100", "1", -1, "2023-11-14T22:13:20Z"),
		fmt.Sprintf(tr, "buy", "100", "1", 10, "2023-11-14T22:13:20Z"),
		fmt.Sprintf(tr, "buy", "100", "1", 9000000000000000000, "2023-11-14T22:13:20Z"),
		fmt.Sprintf(tr, "buy", "101", "1", 13, "1970-01-01T00:00:00Z"),
	} {
		if err := rm.handleKraken([]byte(m), now); err != nil {
			t.Fatal(err)
		}
	}
	if rm.status.Trades[kk] != 2 {
		t.Fatalf("kraken trades=%d want 2", rm.status.Trades[kk])
	}
	if rm.status.BadTrades[kk] != 4 {
		t.Fatalf("kraken bad_trades=%d want 4", rm.status.BadTrades[kk])
	}
	if rm.status.DupTrades[kk] != 2 {
		t.Fatalf("kraken dup_trades=%d want 2", rm.status.DupTrades[kk])
	}
	if rm.status.BadTime[kk] != 1 {
		t.Fatalf("kraken bad_time=%d want 1", rm.status.BadTime[kk])
	}
}

func TestTradeRowLocalReceiveTimestamp(t *testing.T) {
	r := newTestRecorder(t)
	exchTime := time.Unix(1700000000, 0)
	if err := r.addTrade("BTC-USD", exchTime, 100.5, 0.25, "b", 42); err != nil {
		t.Fatal(err)
	}
	if err := r.flush(); err != nil {
		t.Fatal(err)
	}
	var lines [][]byte
	if err := ReadRows(filepath.Join(r.cfg.Dir, "ticks", "BTC-USD", "2023-11-14.jsonl.gz"), func(line []byte) error {
		lines = append(lines, append([]byte(nil), line...))
		return nil
	}); err != nil {
		t.Fatal(err)
	}
	if len(lines) != 1 {
		t.Fatalf("got %d rows, want 1", len(lines))
	}
	if !bytes.HasPrefix(lines[0], []byte(`{"t":`)) {
		t.Fatalf("marshaled TradeRow must start with {\"t\":, got %s", lines[0])
	}
	var row TradeRow
	if err := json.Unmarshal(lines[0], &row); err != nil {
		t.Fatal(err)
	}
	if row.Lt <= 0 {
		t.Fatalf("expected Lt > 0, got %d", row.Lt)
	}
}

// A corrupt id right after the first trade must not cost the next good trade.
func TestTradeAfterACorruptIDIsStored(t *testing.T) {
	r := newMultiRecorder(t)
	now := time.Unix(1700000000, 0)
	for _, id := range []int64{1000, 3000000000, 1001, 1002} {
		if err := r.addTrade("binanceus-BTCUSDT", now, 100, 1, "b", id); err != nil {
			t.Fatal(err)
		}
	}
	if n, gaps := r.status.Trades["binanceus-BTCUSDT"], r.status.TradeGaps["binanceus-BTCUSDT"]; n != 3 || gaps != 0 {
		t.Fatalf("stored %d trades with %d gaps, want 3 and 0", n, gaps)
	}
}

// Once a lower id proves the first id was the corrupt one, later ids are confirmed and gaps count normally.
func TestCorruptFirstTradeIDIsConfirmedAfterReset(t *testing.T) {
	r := newMultiRecorder(t)
	now := time.Unix(1700000000, 0)
	key := "binanceus-BTCUSDT"
	for _, id := range []int64{3000000000, 1000, 1005} {
		if err := r.addTrade(key, now, 100, 1, "b", id); err != nil {
			t.Fatal(err)
		}
	}
	r.mu.Lock()
	unconfirmed := r.idUnconfirmed[key]
	r.mu.Unlock()
	if unconfirmed {
		t.Fatal("idUnconfirmed must clear after the lower id proves the first id was corrupt")
	}
	if n, gaps := r.status.Trades[key], r.status.TradeGaps[key]; n != 3 || gaps != 4 {
		t.Fatalf("stored %d trades with %d gaps, want 3 and 4", n, gaps)
	}
}
