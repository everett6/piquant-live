package execution

import (
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"crypto/sha512"
	"encoding/base64"
	"errors"
	"io"
	"net/http"
	"net/http/httptest"
	"net/url"
	"strconv"
	"strings"
	"testing"
	"time"
)

func testKrakenSecret() (string, []byte) {
	raw := []byte("kraken-test-secret-bytes-0123456789abcdef")
	return base64.StdEncoding.EncodeToString(raw), raw
}

func expectedKrakenSign(decodedSecret []byte, path, nonce, postData string) string {
	sha := sha256.Sum256([]byte(nonce + postData))
	mac := hmac.New(sha512.New, decodedSecret)
	mac.Write([]byte(path))
	mac.Write(sha[:])
	return base64.StdEncoding.EncodeToString(mac.Sum(nil))
}

func TestKrakenNewClientValidation(t *testing.T) {
	secretB64, _ := testKrakenSecret()
	if _, err := NewKrakenSpotClient(KrakenConfig{APIKey: "", APISecret: secretB64}); err == nil {
		t.Fatal("expected error for empty APIKey")
	}
	if _, err := NewKrakenSpotClient(KrakenConfig{APIKey: "k", APISecret: ""}); err == nil {
		t.Fatal("expected error for empty APISecret")
	}
	if _, err := NewKrakenSpotClient(KrakenConfig{APIKey: "k", APISecret: "not-valid-base64!!!"}); err == nil {
		t.Fatal("expected error for invalid base64 APISecret")
	}
	c, err := NewKrakenSpotClient(KrakenConfig{APIKey: "k", APISecret: secretB64})
	if err != nil {
		t.Fatalf("unexpected error: %v", err)
	}
	if c.Name() != "kraken" {
		t.Fatalf("expected name kraken, got %q", c.Name())
	}
	if c.BaseURL != DefaultKrakenBaseURL {
		t.Fatalf("expected default base URL %q, got %q", DefaultKrakenBaseURL, c.BaseURL)
	}
}

func TestKrakenSignAndMonotonicNonce(t *testing.T) {
	secretB64, secretRaw := testKrakenSecret()
	fixedTime := time.Unix(1700000000, 123456000)

	var nonces []int64
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/0/private/Balance" {
			t.Errorf("unexpected path %s", r.URL.Path)
		}
		if r.Header.Get("API-Key") != "test-key" {
			t.Errorf("unexpected API-Key header %q", r.Header.Get("API-Key"))
		}
		bodyBytes, err := io.ReadAll(r.Body)
		if err != nil {
			t.Errorf("read body: %v", err)
			http.Error(w, "bad", http.StatusBadRequest)
			return
		}
		postData := string(bodyBytes)
		form, err := url.ParseQuery(postData)
		if err != nil {
			t.Errorf("parse form: %v", err)
			http.Error(w, "bad", http.StatusBadRequest)
			return
		}
		nonceStr := form.Get("nonce")
		nonceVal, err := strconv.ParseInt(nonceStr, 10, 64)
		if err != nil {
			t.Errorf("invalid nonce %q: %v", nonceStr, err)
		}
		nonces = append(nonces, nonceVal)

		wantSig := expectedKrakenSign(secretRaw, r.URL.Path, nonceStr, postData)
		if gotSig := r.Header.Get("API-Sign"); gotSig != wantSig {
			t.Errorf("API-Sign mismatch: got %q want %q", gotSig, wantSig)
		}
		_, _ = w.Write([]byte(`{"error":[],"result":{"ZUSD":"100.5"}}`))
	}))
	defer srv.Close()

	// Clock returns constant timestamp; nonces must still strictly increase.
	c, err := NewKrakenSpotClient(KrakenConfig{
		APIKey:     "test-key",
		APISecret:  secretB64,
		BaseURL:    srv.URL,
		HTTPClient: srv.Client(),
		NowFunc:    func() time.Time { return fixedTime },
	})
	if err != nil {
		t.Fatal(err)
	}
	for i := 0; i < 3; i++ {
		if _, err := c.GetBalances(context.Background()); err != nil {
			t.Fatalf("call %d failed: %v", i, err)
		}
	}
	if len(nonces) != 3 {
		t.Fatalf("expected 3 nonces, got %d", len(nonces))
	}
	if !(nonces[0] < nonces[1] && nonces[1] < nonces[2]) {
		t.Fatalf("expected strictly increasing nonces, got %v", nonces)
	}
}

func TestKrakenGetBalances(t *testing.T) {
	secretB64, _ := testKrakenSecret()

	tests := []struct {
		name    string
		body    string
		wantErr bool
		want    map[string]float64
	}{
		{
			name: "normalizes asset codes",
			body: `{"error":[],"result":{"XXBT":"1.25","XETH":"3.5","ZUSD":"2500.75","XLTC":"10.0","SOL":"4.2"}}`,
			want: map[string]float64{"BTC": 1.25, "ETH": 3.5, "USD": 2500.75, "LTC": 10.0, "SOL": 4.2},
		},
		{
			name:    "rejects +Inf",
			body:    `{"error":[],"result":{"XXBT":"Inf"}}`,
			wantErr: true,
		},
		{
			name:    "rejects -Inf",
			body:    `{"error":[],"result":{"ZUSD":"-Inf"}}`,
			wantErr: true,
		},
		{
			name:    "rejects NaN",
			body:    `{"error":[],"result":{"XETH":"NaN"}}`,
			wantErr: true,
		},
		{
			name:    "rejects negative",
			body:    `{"error":[],"result":{"ZUSD":"-0.01"}}`,
			wantErr: true,
		},
	}

	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				_, _ = w.Write([]byte(tc.body))
			}))
			defer srv.Close()

			c, err := NewKrakenSpotClient(KrakenConfig{
				APIKey:     "k",
				APISecret:  secretB64,
				BaseURL:    srv.URL,
				HTTPClient: srv.Client(),
			})
			if err != nil {
				t.Fatal(err)
			}
			got, err := c.GetBalances(context.Background())
			if tc.wantErr {
				if err == nil {
					t.Fatalf("expected error, got balances %v", got)
				}
				return
			}
			if err != nil {
				t.Fatalf("unexpected error: %v", err)
			}
			if len(got) != len(tc.want) {
				t.Fatalf("balance count mismatch: got %v want %v", got, tc.want)
			}
			for k, wv := range tc.want {
				if got[k] != wv {
					t.Fatalf("balance[%s]: got %v want %v", k, got[k], wv)
				}
			}
		})
	}
}

func TestKrakenGetQuote(t *testing.T) {
	secretB64, _ := testKrakenSecret()
	fixedTime := time.Unix(1700000100, 0).UTC()

	tests := []struct {
		name      string
		symbol    string
		wantPair  string
		body      string
		wantErr   bool
		wantBid   float64
		wantAsk   float64
	}{
		{
			name:     "valid BTC-USD mapped to XBTUSD",
			symbol:   "BTC-USD",
			wantPair: "XBTUSD",
			body:     `{"error":[],"result":{"XXBTZUSD":{"b":["50000.0","1","1"],"a":["50010.0","2","2"]}}}`,
			wantBid:  50000.0,
			wantAsk:  50010.0,
		},
		{
			name:     "crossed book rejected",
			symbol:   "ETH-USD",
			wantPair: "ETHUSD",
			body:     `{"error":[],"result":{"XETHZUSD":{"b":["3001.0","1","1"],"a":["3000.0","2","2"]}}}`,
			wantErr:  true,
		},
		{
			name:     "negative bid rejected",
			symbol:   "ETH-USD",
			wantPair: "ETHUSD",
			body:     `{"error":[],"result":{"XETHZUSD":{"b":["-1.0","1","1"],"a":["3000.0","2","2"]}}}`,
			wantErr:  true,
		},
		{
			name:     "infinite ask rejected",
			symbol:   "ETH-USD",
			wantPair: "ETHUSD",
			body:     `{"error":[],"result":{"XETHZUSD":{"b":["3000.0","1","1"],"a":["+Inf","2","2"]}}}`,
			wantErr:  true,
		},
	}

	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				if r.Method != http.MethodGet {
					t.Errorf("expected GET, got %s", r.Method)
				}
				if r.URL.Path != "/0/public/Ticker" {
					t.Errorf("unexpected path %s", r.URL.Path)
				}
				if gotPair := r.URL.Query().Get("pair"); gotPair != tc.wantPair {
					t.Errorf("expected pair %q, got %q", tc.wantPair, gotPair)
				}
				if r.Header.Get("API-Sign") != "" {
					t.Errorf("public Ticker should not be signed")
				}
				_, _ = w.Write([]byte(tc.body))
			}))
			defer srv.Close()

			c, err := NewKrakenSpotClient(KrakenConfig{
				APIKey:     "k",
				APISecret:  secretB64,
				BaseURL:    srv.URL,
				HTTPClient: srv.Client(),
				NowFunc:    func() time.Time { return fixedTime },
			})
			if err != nil {
				t.Fatal(err)
			}
			q, err := c.GetQuote(context.Background(), tc.symbol)
			if tc.wantErr {
				if err == nil {
					t.Fatalf("expected error, got quote %+v", q)
				}
				return
			}
			if err != nil {
				t.Fatalf("unexpected error: %v", err)
			}
			if q.Bid != tc.wantBid || q.Ask != tc.wantAsk || q.Mid != 0.5*(tc.wantBid+tc.wantAsk) {
				t.Fatalf("unexpected quote %+v", q)
			}
			if !q.Timestamp.Equal(fixedTime) {
				t.Fatalf("expected timestamp %v, got %v", fixedTime, q.Timestamp)
			}
		})
	}
}

func TestKrakenPlaceLimitOrder(t *testing.T) {
	secretB64, _ := testKrakenSecret()

	t.Run("post_only sends oflags=post and returns OPEN receipt", func(t *testing.T) {
		srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			if r.URL.Path != "/0/private/AddOrder" {
				t.Errorf("unexpected path %s", r.URL.Path)
			}
			body, _ := io.ReadAll(r.Body)
			form, _ := url.ParseQuery(string(body))
			if form.Get("ordertype") != "limit" {
				t.Errorf("expected ordertype=limit, got %q", form.Get("ordertype"))
			}
			if form.Get("type") != "buy" {
				t.Errorf("expected type=buy, got %q", form.Get("type"))
			}
			if form.Get("pair") != "XBTUSD" {
				t.Errorf("expected pair=XBTUSD, got %q", form.Get("pair"))
			}
			if form.Get("oflags") != "post" {
				t.Errorf("expected oflags=post, got %q", form.Get("oflags"))
			}
			_, _ = w.Write([]byte(`{"error":[],"result":{"descr":{"order":"buy 0.1 XBTUSD @ limit 49000.0"},"txid":["OABCDE-12345-FGHIJ"]}}`))
		}))
		defer srv.Close()

		c, err := NewKrakenSpotClient(KrakenConfig{APIKey: "k", APISecret: secretB64, BaseURL: srv.URL, HTTPClient: srv.Client()})
		if err != nil {
			t.Fatal(err)
		}
		rec, err := c.PlaceLimitOrder(context.Background(), LimitOrderRequest{
			ClientOrderID: "cid-1",
			Symbol:        "BTC-USD",
			Side:          "BUY",
			Price:         49000,
			Quantity:      0.1,
			PostOnly:      true,
		})
		if err != nil {
			t.Fatalf("unexpected error: %v", err)
		}
		if rec.OrderID != "OABCDE-12345-FGHIJ" || rec.Status != "OPEN" || !rec.PostOnly {
			t.Fatalf("unexpected receipt %+v", rec)
		}
	})

	t.Run("EOrder:Insufficient funds wraps ErrOrderRejected", func(t *testing.T) {
		srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			_, _ = w.Write([]byte(`{"error":["EOrder:Insufficient funds"]}`))
		}))
		defer srv.Close()

		c, err := NewKrakenSpotClient(KrakenConfig{APIKey: "k", APISecret: secretB64, BaseURL: srv.URL, HTTPClient: srv.Client()})
		if err != nil {
			t.Fatal(err)
		}
		_, err = c.PlaceLimitOrder(context.Background(), LimitOrderRequest{
			Symbol: "ETH-USD", Side: "SELL", Price: 3000, Quantity: 1, PostOnly: true,
		})
		if !errors.Is(err, ErrOrderRejected) {
			t.Fatalf("expected ErrOrderRejected, got %v", err)
		}
	})

	t.Run("EGeneral:Invalid arguments wraps ErrOrderRejected", func(t *testing.T) {
		srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			_, _ = w.Write([]byte(`{"error":["EGeneral:Invalid arguments:volume"]}`))
		}))
		defer srv.Close()

		c, err := NewKrakenSpotClient(KrakenConfig{APIKey: "k", APISecret: secretB64, BaseURL: srv.URL, HTTPClient: srv.Client()})
		if err != nil {
			t.Fatal(err)
		}
		_, err = c.PlaceLimitOrder(context.Background(), LimitOrderRequest{
			Symbol: "ETH-USD", Side: "BUY", Price: 3000, Quantity: 0.0001,
		})
		if !errors.Is(err, ErrOrderRejected) {
			t.Fatalf("expected ErrOrderRejected, got %v", err)
		}
	})

	t.Run("HTTP 503 is NOT wrapped with ErrOrderRejected", func(t *testing.T) {
		srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			http.Error(w, "service unavailable", http.StatusServiceUnavailable)
		}))
		defer srv.Close()

		c, err := NewKrakenSpotClient(KrakenConfig{APIKey: "k", APISecret: secretB64, BaseURL: srv.URL, HTTPClient: srv.Client()})
		if err != nil {
			t.Fatal(err)
		}
		_, err = c.PlaceLimitOrder(context.Background(), LimitOrderRequest{
			Symbol: "BTC-USD", Side: "BUY", Price: 50000, Quantity: 0.1, PostOnly: true,
		})
		if err == nil {
			t.Fatal("expected error on 503")
		}
		if errors.Is(err, ErrOrderRejected) {
			t.Fatalf("HTTP 503 must NOT wrap ErrOrderRejected, got %v", err)
		}
	})
}

func TestKrakenCancelOrder(t *testing.T) {
	secretB64, _ := testKrakenSecret()

	t.Run("success", func(t *testing.T) {
		srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			if r.URL.Path != "/0/private/CancelOrder" {
				t.Errorf("unexpected path %s", r.URL.Path)
			}
			body, _ := io.ReadAll(r.Body)
			form, _ := url.ParseQuery(string(body))
			if form.Get("txid") != "OID-1" {
				t.Errorf("expected txid=OID-1, got %q", form.Get("txid"))
			}
			_, _ = w.Write([]byte(`{"error":[],"result":{"count":1}}`))
		}))
		defer srv.Close()

		c, err := NewKrakenSpotClient(KrakenConfig{APIKey: "k", APISecret: secretB64, BaseURL: srv.URL, HTTPClient: srv.Client()})
		if err != nil {
			t.Fatal(err)
		}
		if err := c.CancelOrder(context.Background(), "OID-1"); err != nil {
			t.Fatalf("unexpected error: %v", err)
		}
	})

	t.Run("unknown order maps to ErrOrderNotFound", func(t *testing.T) {
		srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			_, _ = w.Write([]byte(`{"error":["EOrder:Unknown order"]}`))
		}))
		defer srv.Close()

		c, err := NewKrakenSpotClient(KrakenConfig{APIKey: "k", APISecret: secretB64, BaseURL: srv.URL, HTTPClient: srv.Client()})
		if err != nil {
			t.Fatal(err)
		}
		err = c.CancelOrder(context.Background(), "OID-MISSING")
		if !errors.Is(err, ErrOrderNotFound) {
			t.Fatalf("expected ErrOrderNotFound, got %v", err)
		}
	})
}

func TestKrakenGetOrder(t *testing.T) {
	secretB64, _ := testKrakenSecret()

	t.Run("valid closed order", func(t *testing.T) {
		srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			if r.URL.Path != "/0/private/QueryOrders" {
				t.Errorf("unexpected path %s", r.URL.Path)
			}
			_, _ = w.Write([]byte(`{
				"error": [],
				"result": {
					"OID-42": {
						"status": "closed",
						"opentm": 1700000200.5,
						"vol": "0.25000000",
						"vol_exec": "0.25000000",
						"price": "50123.40000",
						"oflags": "post,fciq",
						"descr": {"pair": "XBTUSD", "type": "buy", "price": "50123.40"}
					}
				}
			}`))
		}))
		defer srv.Close()

		c, err := NewKrakenSpotClient(KrakenConfig{APIKey: "k", APISecret: secretB64, BaseURL: srv.URL, HTTPClient: srv.Client()})
		if err != nil {
			t.Fatal(err)
		}
		rec, err := c.GetOrder(context.Background(), "OID-42")
		if err != nil {
			t.Fatalf("unexpected error: %v", err)
		}
		if rec.OrderID != "OID-42" || rec.Status != "FILLED" || rec.FilledQty != 0.25 || rec.Quantity != 0.25 || rec.Price != 50123.4 || !rec.PostOnly {
			t.Fatalf("unexpected receipt %+v", rec)
		}
	})

	t.Run("missing order maps to ErrOrderNotFound", func(t *testing.T) {
		srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			_, _ = w.Write([]byte(`{"error":[],"result":{}}`))
		}))
		defer srv.Close()

		c, err := NewKrakenSpotClient(KrakenConfig{APIKey: "k", APISecret: secretB64, BaseURL: srv.URL, HTTPClient: srv.Client()})
		if err != nil {
			t.Fatal(err)
		}
		_, err = c.GetOrder(context.Background(), "OID-NONE")
		if !errors.Is(err, ErrOrderNotFound) {
			t.Fatalf("expected ErrOrderNotFound, got %v", err)
		}
	})

	t.Run("unknown order error maps to ErrOrderNotFound", func(t *testing.T) {
		srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			_, _ = w.Write([]byte(`{"error":["EOrder:Unknown order"]}`))
		}))
		defer srv.Close()

		c, err := NewKrakenSpotClient(KrakenConfig{APIKey: "k", APISecret: secretB64, BaseURL: srv.URL, HTTPClient: srv.Client()})
		if err != nil {
			t.Fatal(err)
		}
		_, err = c.GetOrder(context.Background(), "OID-NONE")
		if !errors.Is(err, ErrOrderNotFound) {
			t.Fatalf("expected ErrOrderNotFound, got %v", err)
		}
	})
}

func TestKrakenNormalizePair(t *testing.T) {
	cases := map[string]string{
		"BTC-USD":  "XBTUSD",
		"BTCUSD":   "XBTUSD",
		"ETH-USD":  "ETHUSD",
		"ETHUSD":   "ETHUSD",
		"DOGE-USD": "XDGUSD",
		"SOL/USD":  "SOLUSD",
		"XBTUSD":   "XBTUSD",
		"XXBTZUSD": "XXBTZUSD",
		"XETHZUSD": "XETHZUSD",
	}
	for in, want := range cases {
		if got := normalizeKrakenPair(in); got != want {
			t.Errorf("normalizeKrakenPair(%q) = %q, want %q", in, got, want)
		}
	}
	// Quick sanity check that errors.Is works cleanly with strings.Contains not needed elsewhere.
	if !strings.Contains(NewKrakenAssetCheck(), "BTC") {
		t.Fatal("asset check failed")
	}
}

func NewKrakenAssetCheck() string {
	return normalizeKrakenAsset("XXBT")
}
