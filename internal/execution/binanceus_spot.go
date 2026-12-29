package execution

import (
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"math"
	"net/http"
	"net/url"
	"strconv"
	"strings"
	"sync"
	"time"
)

const (
	// DefaultBinanceUSBaseURL is the production Binance.US spot REST API base URL.
	DefaultBinanceUSBaseURL = "https://api.binance.us"
	// DefaultBinanceUSRecvWindowMs is the default signed request receive window in milliseconds.
	DefaultBinanceUSRecvWindowMs int64 = 5000
	// maxBinanceUSResponseBytes bounds HTTP response bodies read from Binance.US endpoints.
	maxBinanceUSResponseBytes = 4 << 20
)

// BinanceUSConfig configures BinanceUSSpotClient.
type BinanceUSConfig struct {
	APIKey       string
	APISecret    string
	BaseURL      string
	HTTPClient   *http.Client
	RecvWindowMs int64
	NowFunc      func() time.Time
}

// BinanceUSSpotClient implements VenueClient and ClientOrderLookup for the Binance.US spot REST API.
type BinanceUSSpotClient struct {
	apiKey       string
	apiSecret    []byte
	baseURL      string
	httpClient   *http.Client
	recvWindowMs int64
	now          func() time.Time

	symMu        sync.RWMutex
	orderSymbols map[string]string
}

var (
	_ VenueClient       = (*BinanceUSSpotClient)(nil)
	_ ClientOrderLookup = (*BinanceUSSpotClient)(nil)
)

// NewBinanceUSSpotClient constructs a BinanceUSSpotClient after validating required credentials.
func NewBinanceUSSpotClient(cfg BinanceUSConfig) (*BinanceUSSpotClient, error) {
	apiKey := strings.TrimSpace(cfg.APIKey)
	apiSecret := strings.TrimSpace(cfg.APISecret)
	if apiKey == "" {
		return nil, errors.New("binanceus: APIKey is required")
	}
	if apiSecret == "" {
		return nil, errors.New("binanceus: APISecret is required")
	}

	baseURL := strings.TrimRight(strings.TrimSpace(cfg.BaseURL), "/")
	if baseURL == "" {
		baseURL = DefaultBinanceUSBaseURL
	}

	httpClient := cfg.HTTPClient
	if httpClient == nil {
		httpClient = NewOptimizedHTTPClient(10 * time.Second)
	}

	recvWindowMs := cfg.RecvWindowMs
	if recvWindowMs <= 0 {
		recvWindowMs = DefaultBinanceUSRecvWindowMs
	}

	nowFn := cfg.NowFunc
	if nowFn == nil {
		nowFn = time.Now
	}

	return &BinanceUSSpotClient{
		apiKey:       apiKey,
		apiSecret:    []byte(apiSecret),
		baseURL:      baseURL,
		httpClient:   httpClient,
		recvWindowMs: recvWindowMs,
		now:          nowFn,
		orderSymbols: make(map[string]string),
	}, nil
}

// Name returns the canonical venue identifier.
func (c *BinanceUSSpotClient) Name() string {
	return "binanceus"
}

// GetBalances queries GET /api/v3/account and returns available (free) balances keyed by asset.
// This matches CoinbaseSpotClient.GetBalances semantics.
func (c *BinanceUSSpotClient) GetBalances(ctx context.Context) (map[string]float64, error) {
	var resp struct {
		Balances []struct {
			Asset  string `json:"asset"`
			Free   string `json:"free"`
			Locked string `json:"locked"`
		} `json:"balances"`
	}
	if err := c.doSignedJSON(ctx, http.MethodGet, "/api/v3/account", nil, &resp); err != nil {
		return nil, fmt.Errorf("binanceus account: %w", err)
	}

	out := make(map[string]float64, len(resp.Balances))
	for _, b := range resp.Balances {
		asset := strings.ToUpper(strings.TrimSpace(b.Asset))
		if asset == "" {
			continue
		}
		free, ok := parseBinanceNonNegativeFloat(b.Free)
		if !ok {
			return nil, fmt.Errorf("binanceus account: invalid free balance %q for %s", b.Free, asset)
		}
		out[asset] += free
	}
	return out, nil
}

// GetQuote queries the public GET /api/v3/ticker/bookTicker endpoint for top-of-book bid/ask/mid.
func (c *BinanceUSSpotClient) GetQuote(ctx context.Context, symbol string) (Quote, error) {
	sym := normalizeBinanceUSSymbol(symbol)
	if sym == "" {
		return Quote{}, errors.New("binanceus quote: symbol is required")
	}
	params := url.Values{}
	params.Set("symbol", sym)

	var resp struct {
		Symbol   string `json:"symbol"`
		BidPrice string `json:"bidPrice"`
		AskPrice string `json:"askPrice"`
	}
	if err := c.doPublicJSON(ctx, http.MethodGet, "/api/v3/ticker/bookTicker", params, &resp); err != nil {
		return Quote{}, fmt.Errorf("binanceus quote %s: %w", sym, err)
	}

	bid, ok := parseBinancePositiveFloat(resp.BidPrice)
	if !ok {
		return Quote{}, fmt.Errorf("binanceus quote %s: invalid bidPrice %q", sym, resp.BidPrice)
	}
	ask, ok := parseBinancePositiveFloat(resp.AskPrice)
	if !ok || ask < bid {
		return Quote{}, fmt.Errorf("binanceus quote %s: invalid askPrice %q (bid=%.8f)", sym, resp.AskPrice, bid)
	}

	outSym := normalizeBinanceUSSymbol(resp.Symbol)
	if outSym == "" {
		outSym = sym
	}
	return Quote{
		Symbol:    outSym,
		Bid:       bid,
		Ask:       ask,
		Mid:       0.5 * (bid + ask),
		Timestamp: c.clock().UTC(),
	}, nil
}

type binanceUSOrderResponse struct {
	Symbol        string      `json:"symbol"`
	OrderID       json.Number `json:"orderId"`
	ClientOrderID string      `json:"clientOrderId"`
	TransactTime  int64       `json:"transactTime"`
	Time          int64       `json:"time"`
	Price         string      `json:"price"`
	OrigQty       string      `json:"origQty"`
	ExecutedQty   string      `json:"executedQty"`
	Status        string      `json:"status"`
	Type          string      `json:"type"`
	Side          string      `json:"side"`
}

// PlaceLimitOrder submits a limit order via POST /api/v3/order.
// When req.PostOnly is true, it sends type=LIMIT_MAKER (no timeInForce).
// Otherwise it sends type=LIMIT with timeInForce=GTC.
// Definitive 4xx business rejections wrap ErrOrderRejected; network/5xx errors are left unwrapped
// so LiveRouter keeps the order PENDING for reconciliation.
func (c *BinanceUSSpotClient) PlaceLimitOrder(ctx context.Context, req LimitOrderRequest) (OrderReceipt, error) {
	sym := normalizeBinanceUSSymbol(req.Symbol)
	side := strings.ToUpper(strings.TrimSpace(req.Side))
	if sym == "" || (side != "BUY" && side != "SELL") || !isFinitePositive(req.Price) || !isFinitePositive(req.Quantity) {
		return OrderReceipt{}, fmt.Errorf("%w: binanceus order: invalid parameters (symbol=%q side=%q price=%v qty=%v)",
			ErrOrderRejected, req.Symbol, req.Side, req.Price, req.Quantity)
	}

	params := url.Values{}
	params.Set("symbol", sym)
	params.Set("side", side)
	params.Set("quantity", formatDecimal(req.Quantity, 8))
	params.Set("price", formatDecimal(req.Price, 8))
	if req.PostOnly {
		params.Set("type", "LIMIT_MAKER")
	} else {
		params.Set("type", "LIMIT")
		params.Set("timeInForce", "GTC")
	}
	if cid := strings.TrimSpace(req.ClientOrderID); cid != "" {
		params.Set("newClientOrderId", cid)
	}

	var resp binanceUSOrderResponse
	if err := c.doSignedJSON(ctx, http.MethodPost, "/api/v3/order", params, &resp); err != nil {
		if isBinanceUSDefinitiveRejection(err) {
			return OrderReceipt{}, fmt.Errorf("%w: binanceus place order: %w", ErrOrderRejected, err)
		}
		return OrderReceipt{}, fmt.Errorf("binanceus place order: %w", err)
	}

	receipt, err := c.parseOrderResponse(resp, sym, side, req.ClientOrderID, req.Price, req.Quantity, req.PostOnly)
	if err != nil {
		return OrderReceipt{}, fmt.Errorf("binanceus place order: %w", err)
	}
	if strings.TrimSpace(receipt.OrderID) == "" {
		return OrderReceipt{}, errors.New("binanceus place order: empty orderId in response")
	}
	c.rememberOrderSymbol(receipt.OrderID, receipt.Symbol)
	if receipt.SubmittedAt.IsZero() {
		receipt.SubmittedAt = c.clock().UTC()
	}
	return receipt, nil
}

// CancelOrder cancels an open order via DELETE /api/v3/order.
// orderID accepts either "SYMBOL:ORDERID" or a bare order ID previously seen by this client.
func (c *BinanceUSSpotClient) CancelOrder(ctx context.Context, orderID string) error {
	sym, oid, err := c.resolveOrderSymbolID(orderID)
	if err != nil {
		return fmt.Errorf("binanceus cancel: %w", err)
	}
	params := url.Values{}
	params.Set("symbol", sym)
	params.Set("orderId", oid)

	var resp binanceUSOrderResponse
	if err := c.doSignedJSON(ctx, http.MethodDelete, "/api/v3/order", params, &resp); err != nil {
		if isBinanceUSOrderNotFound(err) {
			return fmt.Errorf("binanceus cancel %s: %w: %w", orderID, ErrOrderNotFound, err)
		}
		return fmt.Errorf("binanceus cancel %s: %w", orderID, err)
	}
	return nil
}

// GetOrder fetches order status via GET /api/v3/order.
// orderID accepts either "SYMBOL:ORDERID" or a bare order ID previously seen by this client.
func (c *BinanceUSSpotClient) GetOrder(ctx context.Context, orderID string) (OrderReceipt, error) {
	sym, oid, err := c.resolveOrderSymbolID(orderID)
	if err != nil {
		return OrderReceipt{}, fmt.Errorf("binanceus get_order: %w", err)
	}
	params := url.Values{}
	params.Set("symbol", sym)
	params.Set("orderId", oid)

	var resp binanceUSOrderResponse
	if err := c.doSignedJSON(ctx, http.MethodGet, "/api/v3/order", params, &resp); err != nil {
		if isBinanceUSOrderNotFound(err) {
			return OrderReceipt{}, fmt.Errorf("binanceus get_order %s: %w: %w", orderID, ErrOrderNotFound, err)
		}
		return OrderReceipt{}, fmt.Errorf("binanceus get_order %s: %w", orderID, err)
	}
	receipt, err := c.parseOrderResponse(resp, sym, "", "", 0, 0, false)
	if err != nil {
		return OrderReceipt{}, fmt.Errorf("binanceus get_order %s: %w", orderID, err)
	}
	if receipt.OrderID == "" {
		receipt.OrderID = oid
	}
	c.rememberOrderSymbol(receipt.OrderID, receipt.Symbol)
	return receipt, nil
}

// GetOrderByClientOrderID fetches order status via GET /api/v3/order?symbol=...&origClientOrderId=...
func (c *BinanceUSSpotClient) GetOrderByClientOrderID(ctx context.Context, symbol, clientOrderID string) (OrderReceipt, error) {
	sym := normalizeBinanceUSSymbol(symbol)
	if sym == "" {
		return OrderReceipt{}, errors.New("binanceus get_order_by_client_id: symbol is required")
	}
	cid := strings.TrimSpace(clientOrderID)
	if cid == "" {
		return OrderReceipt{}, errors.New("binanceus get_order_by_client_id: client_order_id is required")
	}
	params := url.Values{}
	params.Set("symbol", sym)
	params.Set("origClientOrderId", cid)

	var resp binanceUSOrderResponse
	if err := c.doSignedJSON(ctx, http.MethodGet, "/api/v3/order", params, &resp); err != nil {
		if isBinanceUSOrderNotFound(err) {
			return OrderReceipt{}, fmt.Errorf("binanceus get_order_by_client_id %s: %w: %w", cid, ErrOrderNotFound, err)
		}
		return OrderReceipt{}, fmt.Errorf("binanceus get_order_by_client_id %s: %w", cid, err)
	}
	receipt, err := c.parseOrderResponse(resp, sym, "", cid, 0, 0, false)
	if err != nil {
		return OrderReceipt{}, fmt.Errorf("binanceus get_order_by_client_id %s: %w", cid, err)
	}
	if receipt.OrderID != "" {
		c.rememberOrderSymbol(receipt.OrderID, receipt.Symbol)
	}
	return receipt, nil
}

func (c *BinanceUSSpotClient) parseOrderResponse(
	resp binanceUSOrderResponse,
	fallbackSymbol, fallbackSide, fallbackClientOrderID string,
	fallbackPrice, fallbackQty float64,
	fallbackPostOnly bool,
) (OrderReceipt, error) {
	sym := normalizeBinanceUSSymbol(resp.Symbol)
	if sym == "" {
		sym = fallbackSymbol
	}
	side := strings.ToUpper(strings.TrimSpace(resp.Side))
	if side == "" {
		side = fallbackSide
	}
	cid := strings.TrimSpace(resp.ClientOrderID)
	if cid == "" {
		cid = strings.TrimSpace(fallbackClientOrderID)
	}

	price := fallbackPrice
	if strings.TrimSpace(resp.Price) != "" {
		v, ok := parseBinanceNonNegativeFloat(resp.Price)
		if !ok {
			return OrderReceipt{}, fmt.Errorf("invalid price %q", resp.Price)
		}
		price = v
	}

	qty := fallbackQty
	if strings.TrimSpace(resp.OrigQty) != "" {
		v, ok := parseBinanceNonNegativeFloat(resp.OrigQty)
		if !ok {
			return OrderReceipt{}, fmt.Errorf("invalid origQty %q", resp.OrigQty)
		}
		qty = v
	}

	var filledQty float64
	if strings.TrimSpace(resp.ExecutedQty) != "" {
		v, ok := parseBinanceNonNegativeFloat(resp.ExecutedQty)
		if !ok {
			return OrderReceipt{}, fmt.Errorf("invalid executedQty %q", resp.ExecutedQty)
		}
		filledQty = v
	}

	var submittedAt time.Time
	switch {
	case resp.TransactTime > 0:
		submittedAt = time.UnixMilli(resp.TransactTime).UTC()
	case resp.Time > 0:
		submittedAt = time.UnixMilli(resp.Time).UTC()
	}

	postOnly := fallbackPostOnly || strings.EqualFold(strings.TrimSpace(resp.Type), "LIMIT_MAKER")

	return OrderReceipt{
		OrderID:       strings.TrimSpace(resp.OrderID.String()),
		ClientOrderID: cid,
		Symbol:        sym,
		Side:          side,
		Price:         price,
		Quantity:      qty,
		PostOnly:      postOnly,
		Status:        strings.ToUpper(strings.TrimSpace(resp.Status)),
		FilledQty:     filledQty,
		DryRun:        false,
		SubmittedAt:   submittedAt,
	}, nil
}

func (c *BinanceUSSpotClient) rememberOrderSymbol(orderID, symbol string) {
	oid := strings.TrimSpace(orderID)
	sym := normalizeBinanceUSSymbol(symbol)
	if oid == "" || sym == "" {
		return
	}
	c.symMu.Lock()
	c.orderSymbols[oid] = sym
	c.symMu.Unlock()
}

func (c *BinanceUSSpotClient) resolveOrderSymbolID(raw string) (string, string, error) {
	trimmed := strings.TrimSpace(raw)
	if trimmed == "" {
		return "", "", errors.New("order_id is required")
	}
	if left, right, ok := strings.Cut(trimmed, ":"); ok {
		sym := normalizeBinanceUSSymbol(left)
		oid := strings.TrimSpace(right)
		if sym == "" || oid == "" {
			return "", "", fmt.Errorf("invalid composite order_id %q (expected SYMBOL:ORDERID)", raw)
		}
		return sym, oid, nil
	}
	c.symMu.RLock()
	sym := c.orderSymbols[trimmed]
	c.symMu.RUnlock()
	if sym == "" {
		return "", "", fmt.Errorf("unknown symbol for order_id %q (use SYMBOL:ORDERID)", trimmed)
	}
	return sym, trimmed, nil
}

func (c *BinanceUSSpotClient) signQuery(params url.Values) string {
	q := url.Values{}
	for k, vals := range params {
		for _, v := range vals {
			q.Add(k, v)
		}
	}
	q.Set("timestamp", strconv.FormatInt(c.clock().UnixMilli(), 10))
	q.Set("recvWindow", strconv.FormatInt(c.recvWindowMs, 10))
	payload := q.Encode()

	mac := hmac.New(sha256.New, c.apiSecret)
	_, _ = mac.Write([]byte(payload))
	sig := hex.EncodeToString(mac.Sum(nil))
	return payload + "&signature=" + sig
}

func (c *BinanceUSSpotClient) doPublicJSON(ctx context.Context, method, path string, params url.Values, out any) error {
	fullURL := c.baseURL + path
	if len(params) > 0 {
		fullURL += "?" + params.Encode()
	}
	return c.doHTTPJSON(ctx, method, fullURL, false, out)
}

func (c *BinanceUSSpotClient) doSignedJSON(ctx context.Context, method, path string, params url.Values, out any) error {
	signedQuery := c.signQuery(params)
	fullURL := c.baseURL + path + "?" + signedQuery
	return c.doHTTPJSON(ctx, method, fullURL, true, out)
}

func (c *BinanceUSSpotClient) doHTTPJSON(ctx context.Context, method, fullURL string, withAPIKey bool, out any) error {
	req, err := http.NewRequestWithContext(ctx, method, fullURL, nil)
	if err != nil {
		return err
	}
	req.Header.Set("Accept", "application/json")
	if withAPIKey {
		req.Header.Set("X-MBX-APIKEY", c.apiKey)
	}

	resp, err := c.httpClient.Do(req)
	if err != nil {
		return err
	}
	defer resp.Body.Close()

	body, err := io.ReadAll(io.LimitReader(resp.Body, maxBinanceUSResponseBytes))
	if err != nil {
		return err
	}

	if resp.StatusCode < 200 || resp.StatusCode >= 300 {
		apiErr := &binanceUSAPIError{
			status: resp.StatusCode,
			body:   strings.TrimSpace(string(body)),
		}
		var parsed struct {
			Code int    `json:"code"`
			Msg  string `json:"msg"`
		}
		if json.Unmarshal(body, &parsed) == nil {
			apiErr.code = parsed.Code
			apiErr.msg = strings.TrimSpace(parsed.Msg)
		}
		return apiErr
	}

	if out == nil || len(body) == 0 {
		return nil
	}
	if err := json.Unmarshal(body, out); err != nil {
		return fmt.Errorf("decode response: %w", err)
	}
	return nil
}

func (c *BinanceUSSpotClient) clock() time.Time {
	if c.now != nil {
		return c.now()
	}
	return time.Now()
}

type binanceUSAPIError struct {
	status int
	code   int
	msg    string
	body   string
}

func (e *binanceUSAPIError) Error() string {
	if e.code != 0 || e.msg != "" {
		return fmt.Sprintf("HTTP %d (code %d): %s", e.status, e.code, e.msg)
	}
	return fmt.Sprintf("HTTP %d: %s", e.status, e.body)
}

func isBinanceUSOrderNotFound(err error) bool {
	var apiErr *binanceUSAPIError
	if !errors.As(err, &apiErr) {
		return false
	}
	return apiErr.status == http.StatusNotFound || apiErr.code == -2013
}

func isBinanceUSDefinitiveRejection(err error) bool {
	var apiErr *binanceUSAPIError
	if !errors.As(err, &apiErr) {
		return false
	}
	if apiErr.status < 400 || apiErr.status >= 500 {
		return false
	}
	// Known Binance definitive rejection error codes.
	switch apiErr.code {
	case -2010, // NEW_ORDER_REJECTED (e.g. insufficient balance, post-only would take)
		-2011, // CANCEL_REJECTED
		-2014, // BAD_API_KEY_FMT
		-2015, // REJECTED_MBX_KEY
		-1013, // INVALID_MESSAGE / FILTER_FAILURE
		-1021, // INVALID_TIMESTAMP
		-1022, // INVALID_SIGNATURE
		-1100, // ILLEGAL_CHARS
		-1101, // TOO_MANY_PARAMETERS
		-1102, // MANDATORY_PARAM_EMPTY_OR_MALFORMED
		-1104, // UNREAD_PARAMETERS
		-1105, // PARAM_EMPTY
		-1106, // PARAM_NOT_REQUIRED
		-1111, // BAD_PRECISION
		-1116, // INVALID_ORDER_TYPE
		-1117, // INVALID_SIDE
		-1121: // BAD_SYMBOL
		return true
	}
	// Treat standard 4xx client/rate-limit rejections as definitive.
	switch apiErr.status {
	case http.StatusBadRequest, http.StatusUnauthorized, http.StatusForbidden,
		http.StatusNotFound, http.StatusUnprocessableEntity, http.StatusTooManyRequests:
		return true
	default:
		return false
	}
}

func normalizeBinanceUSSymbol(raw string) string {
	s := strings.ToUpper(strings.TrimSpace(raw))
	if s == "" {
		return ""
	}
	var b strings.Builder
	b.Grow(len(s))
	for i := 0; i < len(s); i++ {
		switch s[i] {
		case '-', '/', '_':
			continue
		default:
			b.WriteByte(s[i])
		}
	}
	return b.String()
}

func parseBinanceNonNegativeFloat(raw string) (float64, bool) {
	v, err := strconv.ParseFloat(strings.TrimSpace(raw), 64)
	if err != nil || math.IsNaN(v) || math.IsInf(v, 0) || v < 0 {
		return 0, false
	}
	return v, true
}

func parseBinancePositiveFloat(raw string) (float64, bool) {
	v, ok := parseBinanceNonNegativeFloat(raw)
	if !ok || v <= 0 {
		return 0, false
	}
	return v, true
}
