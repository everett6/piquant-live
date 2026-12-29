package execution

import (
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"math"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"
)

func verifyBinanceUSSignature(t *testing.T, r *http.Request, apiKey, apiSecret string) {
	t.Helper()
	if got := r.Header.Get("X-MBX-APIKEY"); got != apiKey {
		t.Fatalf("X-MBX-APIKEY = %q, want %q", got, apiKey)
	}
	rawQuery := r.URL.RawQuery
	idx := strings.LastIndex(rawQuery, "&signature=")
	if idx < 0 {
		t.Fatalf("missing &signature= in query %q", rawQuery)
	}
	payload := rawQuery[:idx]
	gotSig := rawQuery[idx+len("&signature="):]

	mac := hmac.New(sha256.New, []byte(apiSecret))
	_, _ = mac.Write([]byte(payload))
	wantSig := hex.EncodeToString(mac.Sum(nil))
	if gotSig != wantSig {
		t.Fatalf("signature mismatch for %q: got %q want %q", payload, gotSig, wantSig)
	}
}

func newTestBinanceUSClient(t *testing.T, srv *httptest.Server) *BinanceUSSpotClient {
	t.Helper()
	fixed := time.UnixMilli(1700000000123).UTC()
	cli, err := NewBinanceUSSpotClient(BinanceUSConfig{
		APIKey:       "test-api-key",
		APISecret:    "test-api-secret",
		BaseURL:      srv.URL,
		HTTPClient:   srv.Client(),
		RecvWindowMs: 5000,
		NowFunc:      func() time.Time { return fixed },
	})
	if err != nil {
		t.Fatalf("NewBinanceUSSpotClient: %v", err)
	}
	return cli
}

func TestBinanceUS_ConfigValidationAndName(t *testing.T) {
	if _, err := NewBinanceUSSpotClient(BinanceUSConfig{APISecret: "s"}); err == nil {
		t.Fatal("expected error for empty APIKey")
	}
	if _, err := NewBinanceUSSpotClient(BinanceUSConfig{APIKey: "k"}); err == nil {
		t.Fatal("expected error for empty APISecret")
	}
	cli, err := NewBinanceUSSpotClient(BinanceUSConfig{APIKey: "k", APISecret: "s"})
	if err != nil {
		t.Fatalf("unexpected error: %v", err)
	}
	if cli.Name() != "binanceus" {
		t.Fatalf("Name() = %q, want %q", cli.Name(), "binanceus")
	}
	if cli.baseURL != DefaultBinanceUSBaseURL {
		t.Fatalf("baseURL = %q, want %q", cli.baseURL, DefaultBinanceUSBaseURL)
	}
	if cli.recvWindowMs != DefaultBinanceUSRecvWindowMs {
		t.Fatalf("recvWindowMs = %d, want %d", cli.recvWindowMs, DefaultBinanceUSRecvWindowMs)
	}
}

func TestBinanceUS_SymbolNormalization(t *testing.T) {
	cases := []struct {
		in   string
		want string
	}{
		{"BTC-USD", "BTCUSD"},
		{"btc/usd", "BTCUSD"},
		{"eth_usdt", "ETHUSDT"},
		{" BTCUSDT ", "BTCUSDT"},
		{"", ""},
	}
	for _, tc := range cases {
		if got := normalizeBinanceUSSymbol(tc.in); got != tc.want {
			t.Errorf("normalizeBinanceUSSymbol(%q) = %q, want %q", tc.in, got, tc.want)
		}
	}
}

func TestBinanceUS_GetBalancesAndSignature(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodGet || r.URL.Path != "/api/v3/account" {
			t.Fatalf("unexpected request: %s %s", r.Method, r.URL.Path)
		}
		verifyBinanceUSSignature(t, r, "test-api-key", "test-api-secret")
		if r.URL.Query().Get("timestamp") != "1700000000123" {
			t.Fatalf("timestamp = %q, want 1700000000123", r.URL.Query().Get("timestamp"))
		}
		if r.URL.Query().Get("recvWindow") != "5000" {
			t.Fatalf("recvWindow = %q, want 5000", r.URL.Query().Get("recvWindow"))
		}
		_, _ = w.Write([]byte(`{"balances":[{"asset":"USD","free":"1234.56","locked":"50.0"},{"asset":"BTC","free":"0.25","locked":"0.01"}]}`))
	}))
	defer srv.Close()

	cli := newTestBinanceUSClient(t, srv)
	bals, err := cli.GetBalances(context.Background())
	if err != nil {
		t.Fatalf("GetBalances: %v", err)
	}
	if bals["USD"] != 1234.56 {
		t.Fatalf("USD = %v, want 1234.56", bals["USD"])
	}
	if bals["BTC"] != 0.25 {
		t.Fatalf("BTC = %v, want 0.25", bals["BTC"])
	}
}

func TestBinanceUS_GetBalancesRejectsInvalidFloat(t *testing.T) {
	for _, bad := range []string{"NaN", "Inf", "-Inf", "-1.0"} {
		t.Run(bad, func(t *testing.T) {
			srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				_, _ = w.Write([]byte(`{"balances":[{"asset":"USD","free":"` + bad + `","locked":"0"}]}`))
			}))
			defer srv.Close()
			cli := newTestBinanceUSClient(t, srv)
			if _, err := cli.GetBalances(context.Background()); err == nil {
				t.Fatalf("expected error for free=%q", bad)
			}
		})
	}
}

func TestBinanceUS_GetQuote(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodGet || r.URL.Path != "/api/v3/ticker/bookTicker" {
			t.Fatalf("unexpected request: %s %s", r.Method, r.URL.Path)
		}
		if r.Header.Get("X-MBX-APIKEY") != "" {
			t.Fatal("bookTicker is public and must not send X-MBX-APIKEY")
		}
		sym := r.URL.Query().Get("symbol")
		switch sym {
		case "BTCUSD":
			_, _ = w.Write([]byte(`{"symbol":"BTCUSD","bidPrice":"50000.00","askPrice":"50010.00"}`))
		case "CROSSED":
			_, _ = w.Write([]byte(`{"symbol":"CROSSED","bidPrice":"100.00","askPrice":"99.00"}`))
		case "NANBID":
			_, _ = w.Write([]byte(`{"symbol":"NANBID","bidPrice":"NaN","askPrice":"100.00"}`))
		case "INFASK":
			_, _ = w.Write([]byte(`{"symbol":"INFASK","bidPrice":"100.00","askPrice":"+Inf"}`))
		default:
			http.NotFound(w, r)
		}
	}))
	defer srv.Close()

	cli := newTestBinanceUSClient(t, srv)
	q, err := cli.GetQuote(context.Background(), "BTC-USD")
	if err != nil {
		t.Fatalf("GetQuote: %v", err)
	}
	if q.Symbol != "BTCUSD" || q.Bid != 50000 || q.Ask != 50010 || q.Mid != 50005 {
		t.Fatalf("unexpected quote: %+v", q)
	}

	for _, badSym := range []string{"CROSSED", "NANBID", "INFASK", ""} {
		if _, err := cli.GetQuote(context.Background(), badSym); err == nil {
			t.Fatalf("expected error for symbol %q", badSym)
		}
	}
}

func TestBinanceUS_PlaceLimitOrder_PostOnlyAndGTC(t *testing.T) {
	var seenTypes []string
	var seenTIFs []string

	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodPost || r.URL.Path != "/api/v3/order" {
			t.Fatalf("unexpected request: %s %s", r.Method, r.URL.Path)
		}
		verifyBinanceUSSignature(t, r, "test-api-key", "test-api-secret")
		q := r.URL.Query()
		seenTypes = append(seenTypes, q.Get("type"))
		seenTIFs = append(seenTIFs, q.Get("timeInForce"))
		if q.Get("symbol") != "BTCUSD" {
			t.Fatalf("symbol = %q, want BTCUSD", q.Get("symbol"))
		}
		_, _ = w.Write([]byte(`{
			"symbol":"BTCUSD",
			"orderId":987654,
			"clientOrderId":"` + q.Get("newClientOrderId") + `",
			"transactTime":1700000000500,
			"price":"49900.00",
			"origQty":"0.01",
			"executedQty":"0.0",
			"status":"NEW",
			"type":"` + q.Get("type") + `",
			"side":"BUY"
		}`))
	}))
	defer srv.Close()

	cli := newTestBinanceUSClient(t, srv)

	// Post-only -> LIMIT_MAKER without timeInForce
	rec1, err := cli.PlaceLimitOrder(context.Background(), LimitOrderRequest{
		ClientOrderID: "cid-1",
		Symbol:        "BTC-USD",
		Side:          "BUY",
		Price:         49900,
		Quantity:      0.01,
		PostOnly:      true,
	})
	if err != nil {
		t.Fatalf("PlaceLimitOrder post-only: %v", err)
	}
	if rec1.OrderID != "987654" || !rec1.PostOnly || rec1.Status != "NEW" {
		t.Fatalf("unexpected receipt: %+v", rec1)
	}

	// Non-post-only -> LIMIT with GTC
	rec2, err := cli.PlaceLimitOrder(context.Background(), LimitOrderRequest{
		ClientOrderID: "cid-2",
		Symbol:        "BTC/USD",
		Side:          "BUY",
		Price:         49900,
		Quantity:      0.01,
		PostOnly:      false,
	})
	if err != nil {
		t.Fatalf("PlaceLimitOrder GTC: %v", err)
	}
	if rec2.PostOnly {
		t.Fatalf("expected PostOnly=false, got true")
	}

	if seenTypes[0] != "LIMIT_MAKER" || seenTIFs[0] != "" {
		t.Fatalf("post-only sent type=%q tif=%q, want LIMIT_MAKER/\"\"", seenTypes[0], seenTIFs[0])
	}
	if seenTypes[1] != "LIMIT" || seenTIFs[1] != "GTC" {
		t.Fatalf("non-post-only sent type=%q tif=%q, want LIMIT/GTC", seenTypes[1], seenTIFs[1])
	}
}

func TestBinanceUS_PlaceLimitOrder_Errors(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Query().Get("newClientOrderId") {
		case "rej-2010":
			w.WriteHeader(http.StatusBadRequest)
			_, _ = w.Write([]byte(`{"code":-2010,"msg":"Account has insufficient balance for requested action."}`))
		case "rej-1013":
			w.WriteHeader(http.StatusBadRequest)
			_, _ = w.Write([]byte(`{"code":-1013,"msg":"Filter failure: LOT_SIZE"}`))
		case "rej-1111":
			w.WriteHeader(http.StatusBadRequest)
			_, _ = w.Write([]byte(`{"code":-1111,"msg":"Precision is over the maximum defined for this asset."}`))
		case "srv-500":
			w.WriteHeader(http.StatusInternalServerError)
			_, _ = w.Write([]byte(`{"code":-1001,"msg":"Internal error; unable to process your request."}`))
		default:
			http.Error(w, "unexpected", http.StatusBadRequest)
		}
	}))
	defer srv.Close()

	cli := newTestBinanceUSClient(t, srv)

	for _, cid := range []string{"rej-2010", "rej-1013", "rej-1111"} {
		_, err := cli.PlaceLimitOrder(context.Background(), LimitOrderRequest{
			ClientOrderID: cid,
			Symbol:        "BTCUSD",
			Side:          "BUY",
			Price:         50000,
			Quantity:      0.01,
			PostOnly:      true,
		})
		if !errors.Is(err, ErrOrderRejected) {
			t.Fatalf("%s: err = %v, want wrapped ErrOrderRejected", cid, err)
		}
	}

	// 5xx must NOT wrap ErrOrderRejected so LiveRouter keeps order PENDING.
	_, err := cli.PlaceLimitOrder(context.Background(), LimitOrderRequest{
		ClientOrderID: "srv-500",
		Symbol:        "BTCUSD",
		Side:          "BUY",
		Price:         50000,
		Quantity:      0.01,
		PostOnly:      true,
	})
	if err == nil {
		t.Fatal("expected error for 500 response")
	}
	if errors.Is(err, ErrOrderRejected) {
		t.Fatalf("500 response must not wrap ErrOrderRejected, got: %v", err)
	}

	// Invalid local parameters must wrap ErrOrderRejected.
	_, err = cli.PlaceLimitOrder(context.Background(), LimitOrderRequest{
		ClientOrderID: "bad-local",
		Symbol:        "BTCUSD",
		Side:          "BUY",
		Price:         math.NaN(),
		Quantity:      0.01,
	})
	if !errors.Is(err, ErrOrderRejected) {
		t.Fatalf("NaN price: err = %v, want wrapped ErrOrderRejected", err)
	}
}

func TestBinanceUS_CancelGetAndClientLookup(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		verifyBinanceUSSignature(t, r, "test-api-key", "test-api-secret")
		q := r.URL.Query()
		switch r.Method {
		case http.MethodPost:
			_, _ = w.Write([]byte(`{"symbol":"ETHUSD","orderId":4242,"clientOrderId":"eth-cid-1","status":"NEW","price":"3000","origQty":"0.5","executedQty":"0","type":"LIMIT_MAKER","side":"SELL"}`))
		case http.MethodGet:
			if q.Get("orderId") == "9999" || q.Get("origClientOrderId") == "missing-cid" {
				w.WriteHeader(http.StatusBadRequest)
				_, _ = w.Write([]byte(`{"code":-2013,"msg":"Order does not exist."}`))
				return
			}
			if q.Get("symbol") != "ETHUSD" {
				t.Fatalf("expected symbol=ETHUSD, got %q", q.Get("symbol"))
			}
			_, _ = w.Write([]byte(`{"symbol":"ETHUSD","orderId":4242,"clientOrderId":"eth-cid-1","status":"PARTIALLY_FILLED","price":"3000","origQty":"0.5","executedQty":"0.2","type":"LIMIT_MAKER","side":"SELL","time":1700000000900}`))
		case http.MethodDelete:
			if q.Get("symbol") != "ETHUSD" || q.Get("orderId") != "4242" {
				t.Fatalf("unexpected delete params: symbol=%q orderId=%q", q.Get("symbol"), q.Get("orderId"))
			}
			_, _ = w.Write([]byte(`{"symbol":"ETHUSD","orderId":4242,"status":"CANCELED"}`))
		default:
			t.Fatalf("unexpected method: %s", r.Method)
		}
	}))
	defer srv.Close()

	cli := newTestBinanceUSClient(t, srv)

	// Populate symbol cache via PlaceLimitOrder
	rec, err := cli.PlaceLimitOrder(context.Background(), LimitOrderRequest{
		ClientOrderID: "eth-cid-1",
		Symbol:        "ETH-USD",
		Side:          "SELL",
		Price:         3000,
		Quantity:      0.5,
		PostOnly:      true,
	})
	if err != nil {
		t.Fatalf("PlaceLimitOrder: %v", err)
	}

	// GetOrder with cached bare orderID
	got, err := cli.GetOrder(context.Background(), rec.OrderID)
	if err != nil {
		t.Fatalf("GetOrder(cached): %v", err)
	}
	if got.FilledQty != 0.2 || got.Status != "PARTIALLY_FILLED" {
		t.Fatalf("unexpected GetOrder receipt: %+v", got)
	}

	// GetOrder with composite SYMBOL:ORDERID
	if _, err := cli.GetOrder(context.Background(), "ETH-USD:4242"); err != nil {
		t.Fatalf("GetOrder(composite): %v", err)
	}

	// GetOrder -2013 -> ErrOrderNotFound
	if _, err := cli.GetOrder(context.Background(), "ETHUSD:9999"); !errors.Is(err, ErrOrderNotFound) {
		t.Fatalf("GetOrder(-2013) err = %v, want ErrOrderNotFound", err)
	}

	// GetOrderByClientOrderID
	byCID, err := cli.GetOrderByClientOrderID(context.Background(), "ETH/USD", "eth-cid-1")
	if err != nil {
		t.Fatalf("GetOrderByClientOrderID: %v", err)
	}
	if byCID.OrderID != "4242" {
		t.Fatalf("byCID.OrderID = %q, want 4242", byCID.OrderID)
	}
	if _, err := cli.GetOrderByClientOrderID(context.Background(), "ETHUSD", "missing-cid"); !errors.Is(err, ErrOrderNotFound) {
		t.Fatalf("GetOrderByClientOrderID(-2013) err = %v, want ErrOrderNotFound", err)
	}

	// CancelOrder with cached bare orderID and composite
	if err := cli.CancelOrder(context.Background(), rec.OrderID); err != nil {
		t.Fatalf("CancelOrder(cached): %v", err)
	}
	if err := cli.CancelOrder(context.Background(), "ETHUSD:4242"); err != nil {
		t.Fatalf("CancelOrder(composite): %v", err)
	}
	if err := cli.CancelOrder(context.Background(), "unknown-oid-no-symbol"); err == nil {
		t.Fatal("expected error for unknown bare orderID without symbol")
	}
}

func TestBinanceUS_RejectsInfAndNegativeFills(t *testing.T) {
	for _, bad := range []string{"+Inf", "-Inf", "NaN", "-0.01"} {
		t.Run("executedQty="+bad, func(t *testing.T) {
			srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				_, _ = w.Write([]byte(`{"symbol":"BTCUSD","orderId":1,"status":"FILLED","price":"50000","origQty":"0.1","executedQty":"` + bad + `","type":"LIMIT_MAKER","side":"BUY"}`))
			}))
			defer srv.Close()
			cli := newTestBinanceUSClient(t, srv)
			if _, err := cli.GetOrder(context.Background(), "BTCUSD:1"); err == nil {
				t.Fatalf("expected error for executedQty=%q", bad)
			}
		})
	}
}
