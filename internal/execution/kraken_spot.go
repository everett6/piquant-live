package execution

import (
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"crypto/sha512"
	"encoding/base64"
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

// DefaultKrakenBaseURL is the production Kraken Spot REST API base URL.
const DefaultKrakenBaseURL = "https://api.kraken.com"

var _ VenueClient = (*KrakenSpotClient)(nil)

// KrakenConfig configures a KrakenSpotClient.
type KrakenConfig struct {
	APIKey     string
	APISecret  string // base64-encoded private key
	BaseURL    string // defaults to DefaultKrakenBaseURL
	HTTPClient *http.Client
	NowFunc    func() time.Time
}

// KrakenSpotClient implements VenueClient against the Kraken Spot REST API.
type KrakenSpotClient struct {
	BaseURL    string
	HTTPClient *http.Client

	apiKey     string
	decodedKey []byte
	now        func() time.Time

	nonceMu   sync.Mutex
	lastNonce int64
}

// NewKrakenSpotClient validates credentials and constructs a KrakenSpotClient.
func NewKrakenSpotClient(cfg KrakenConfig) (*KrakenSpotClient, error) {
	apiKey := strings.TrimSpace(cfg.APIKey)
	if apiKey == "" {
		return nil, errors.New("kraken: APIKey is required")
	}
	secret := strings.TrimSpace(cfg.APISecret)
	if secret == "" {
		return nil, errors.New("kraken: APISecret is required")
	}
	decoded, err := base64.StdEncoding.DecodeString(secret)
	if err != nil || len(decoded) == 0 {
		return nil, errors.New("kraken: APISecret must be valid non-empty base64")
	}
	baseURL := strings.TrimRight(strings.TrimSpace(cfg.BaseURL), "/")
	if baseURL == "" {
		baseURL = DefaultKrakenBaseURL
	}
	httpClient := cfg.HTTPClient
	if httpClient == nil {
		httpClient = NewOptimizedHTTPClient(10 * time.Second)
	}
	nowFn := cfg.NowFunc
	if nowFn == nil {
		nowFn = time.Now
	}
	return &KrakenSpotClient{
		BaseURL:    baseURL,
		HTTPClient: httpClient,
		apiKey:     apiKey,
		decodedKey: decoded,
		now:        nowFn,
	}, nil
}

// Name returns the canonical venue identifier.
func (c *KrakenSpotClient) Name() string {
	return "kraken"
}

func (c *KrakenSpotClient) clock() time.Time {
	if c.now != nil {
		return c.now()
	}
	return time.Now()
}

func (c *KrakenSpotClient) nextNonce() string {
	c.nonceMu.Lock()
	defer c.nonceMu.Unlock()
	n := c.clock().UnixMicro()
	if n <= c.lastNonce {
		n = c.lastNonce + 1
	}
	c.lastNonce = n
	return strconv.FormatInt(n, 10)
}

// krakenSign computes Kraken's API-Sign header value:
// base64(HMAC-SHA512(decodedSecret, path + SHA256(nonce + postData))).
func krakenSign(decodedSecret []byte, path, nonce, postData string) string {
	sha := sha256.New()
	sha.Write([]byte(nonce))
	sha.Write([]byte(postData))
	shaSum := sha.Sum(nil)

	mac := hmac.New(sha512.New, decodedSecret)
	mac.Write([]byte(path))
	mac.Write(shaSum)
	return base64.StdEncoding.EncodeToString(mac.Sum(nil))
}

type krakenResponse[T any] struct {
	Error  []string `json:"error"`
	Result T        `json:"result"`
}

func (c *KrakenSpotClient) doPublicGET(ctx context.Context, pathWithQuery string, out any) error {
	fullURL := strings.TrimRight(c.BaseURL, "/") + pathWithQuery
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, fullURL, nil)
	if err != nil {
		return err
	}
	req.Header.Set("Accept", "application/json")
	return c.executeJSON(req, out)
}

func (c *KrakenSpotClient) doPrivatePOST(ctx context.Context, path string, form url.Values, out any) error {
	if form == nil {
		form = url.Values{}
	}
	nonce := c.nextNonce()
	form.Set("nonce", nonce)
	postData := form.Encode()

	fullURL := strings.TrimRight(c.BaseURL, "/") + path
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, fullURL, strings.NewReader(postData))
	if err != nil {
		return err
	}
	req.Header.Set("Accept", "application/json")
	req.Header.Set("Content-Type", "application/x-www-form-urlencoded")
	req.Header.Set("API-Key", c.apiKey)
	req.Header.Set("API-Sign", krakenSign(c.decodedKey, path, nonce, postData))
	return c.executeJSON(req, out)
}

func (c *KrakenSpotClient) executeJSON(req *http.Request, out any) error {
	client := c.HTTPClient
	if client == nil {
		client = NewOptimizedHTTPClient(10 * time.Second)
	}
	resp, err := client.Do(req)
	if err != nil {
		return err
	}
	defer resp.Body.Close()

	body, err := io.ReadAll(io.LimitReader(resp.Body, 4<<20))
	if err != nil {
		return err
	}
	if resp.StatusCode < 200 || resp.StatusCode >= 300 {
		return &httpStatusError{
			status: resp.StatusCode,
			body:   strings.TrimSpace(string(body)),
		}
	}
	if out != nil {
		if err := json.Unmarshal(body, out); err != nil {
			return fmt.Errorf("kraken: decode JSON: %w", err)
		}
	}
	return nil
}

// GetBalances queries POST /0/private/Balance and returns non-negative finite balances
// keyed by normalized asset code (e.g., XXBT->BTC, XETH->ETH, ZUSD->USD, XLTC->LTC).
func (c *KrakenSpotClient) GetBalances(ctx context.Context) (map[string]float64, error) {
	var resp krakenResponse[map[string]string]
	if err := c.doPrivatePOST(ctx, "/0/private/Balance", url.Values{}, &resp); err != nil {
		return nil, fmt.Errorf("kraken balances: %w", err)
	}
	if len(resp.Error) > 0 {
		return nil, fmt.Errorf("kraken balances: %s", strings.Join(resp.Error, "; "))
	}
	out := make(map[string]float64, len(resp.Result))
	for rawAsset, rawVal := range resp.Result {
		asset := normalizeKrakenAsset(rawAsset)
		if asset == "" {
			continue
		}
		val, err := parseFiniteNonNegative(rawVal)
		if err != nil {
			return nil, fmt.Errorf("kraken balances %s: %w", rawAsset, err)
		}
		out[asset] += val
	}
	return out, nil
}

type krakenTickerEntry struct {
	Ask []string `json:"a"`
	Bid []string `json:"b"`
}

// GetQuote queries GET /0/public/Ticker?pair=<pair> and validates bid/ask finiteness and ordering.
func (c *KrakenSpotClient) GetQuote(ctx context.Context, symbol string) (Quote, error) {
	rawSym := strings.ToUpper(strings.TrimSpace(symbol))
	pair := normalizeKrakenPair(rawSym)
	if pair == "" {
		return Quote{}, errors.New("kraken quote: symbol is required")
	}

	path := "/0/public/Ticker?pair=" + url.QueryEscape(pair)
	var resp krakenResponse[map[string]krakenTickerEntry]
	if err := c.doPublicGET(ctx, path, &resp); err != nil {
		return Quote{}, fmt.Errorf("kraken ticker %s: %w", pair, err)
	}
	if len(resp.Error) > 0 {
		return Quote{}, fmt.Errorf("kraken ticker %s: %s", pair, strings.Join(resp.Error, "; "))
	}
	if len(resp.Result) == 0 {
		return Quote{}, fmt.Errorf("kraken ticker %s: empty result", pair)
	}

	entry, ok := resp.Result[pair]
	if !ok && len(resp.Result) == 1 {
		for _, v := range resp.Result {
			entry = v
			ok = true
		}
	}
	if !ok {
		return Quote{}, fmt.Errorf("kraken ticker %s: pair not found in response", pair)
	}
	if len(entry.Bid) == 0 || len(entry.Ask) == 0 {
		return Quote{}, fmt.Errorf("kraken ticker %s: missing bid/ask levels", pair)
	}

	bid, err := strconv.ParseFloat(strings.TrimSpace(entry.Bid[0]), 64)
	if err != nil || !isFinitePositive(bid) {
		return Quote{}, fmt.Errorf("kraken ticker %s: invalid bid %q", pair, entry.Bid[0])
	}
	ask, err := strconv.ParseFloat(strings.TrimSpace(entry.Ask[0]), 64)
	if err != nil || !isFinitePositive(ask) || ask < bid {
		return Quote{}, fmt.Errorf("kraken ticker %s: invalid ask %q (bid=%.8f)", pair, entry.Ask[0], bid)
	}

	return Quote{
		Symbol:    rawSym,
		Bid:       bid,
		Ask:       ask,
		Mid:       0.5 * (bid + ask),
		Timestamp: c.clock().UTC(),
	}, nil
}

// PlaceLimitOrder submits a limit order via POST /0/private/AddOrder.
// Definitive Kraken rejections (EOrder:*, EGeneral:Invalid arguments) wrap ErrOrderRejected.
// Network, 5xx, and temporary service errors are left unwrapped so LiveRouter treats them as PENDING.
func (c *KrakenSpotClient) PlaceLimitOrder(ctx context.Context, req LimitOrderRequest) (OrderReceipt, error) {
	rawSym := strings.ToUpper(strings.TrimSpace(req.Symbol))
	pair := normalizeKrakenPair(rawSym)
	side := strings.ToUpper(strings.TrimSpace(req.Side))
	if pair == "" || (side != "BUY" && side != "SELL") || !isFinitePositive(req.Price) || !isFinitePositive(req.Quantity) {
		return OrderReceipt{}, fmt.Errorf(
			"%w: kraken order: invalid order parameters (symbol=%q side=%q price=%v qty=%v)",
			ErrOrderRejected, req.Symbol, req.Side, req.Price, req.Quantity,
		)
	}

	form := url.Values{}
	form.Set("ordertype", "limit")
	form.Set("type", strings.ToLower(side))
	form.Set("pair", pair)
	form.Set("price", formatDecimal(req.Price, 8))
	form.Set("volume", formatDecimal(req.Quantity, 8))
	if req.PostOnly {
		form.Set("oflags", "post")
	}

	var resp krakenResponse[struct {
		TXID []string `json:"txid"`
	}]
	if err := c.doPrivatePOST(ctx, "/0/private/AddOrder", form, &resp); err != nil {
		// Leave network, HTTP 5xx, and decode errors unwrapped so LiveRouter keeps order PENDING.
		return OrderReceipt{}, fmt.Errorf("kraken place order: %w", err)
	}
	if len(resp.Error) > 0 {
		msg := strings.Join(resp.Error, "; ")
		if isDefinitiveKrakenRejection(resp.Error) {
			return OrderReceipt{}, fmt.Errorf("%w: kraken place order: %s", ErrOrderRejected, msg)
		}
		return OrderReceipt{}, fmt.Errorf("kraken place order: %s", msg)
	}
	if len(resp.Result.TXID) == 0 || strings.TrimSpace(resp.Result.TXID[0]) == "" {
		return OrderReceipt{}, errors.New("kraken place order: empty txid in success response")
	}

	return OrderReceipt{
		OrderID:       strings.TrimSpace(resp.Result.TXID[0]),
		ClientOrderID: req.ClientOrderID,
		Symbol:        rawSym,
		Side:          side,
		Price:         req.Price,
		Quantity:      req.Quantity,
		PostOnly:      req.PostOnly,
		Status:        "OPEN",
		FilledQty:     0,
		DryRun:        false,
		SubmittedAt:   c.clock().UTC(),
	}, nil
}

// CancelOrder cancels an order via POST /0/private/CancelOrder.
func (c *KrakenSpotClient) CancelOrder(ctx context.Context, orderID string) error {
	orderID = strings.TrimSpace(orderID)
	if orderID == "" {
		return errors.New("kraken cancel: order_id is required")
	}
	form := url.Values{}
	form.Set("txid", orderID)

	var resp krakenResponse[struct {
		Count int `json:"count"`
	}]
	if err := c.doPrivatePOST(ctx, "/0/private/CancelOrder", form, &resp); err != nil {
		return fmt.Errorf("kraken cancel %s: %w", orderID, err)
	}
	if len(resp.Error) > 0 {
		msg := strings.Join(resp.Error, "; ")
		if isKrakenOrderNotFound(resp.Error) {
			return fmt.Errorf("kraken cancel %s: %w: %s", orderID, ErrOrderNotFound, msg)
		}
		return fmt.Errorf("kraken cancel %s: %s", orderID, msg)
	}
	return nil
}

type krakenQueryOrder struct {
	Status  string  `json:"status"`
	OpenTm  float64 `json:"opentm"`
	Vol     string  `json:"vol"`
	VolExec string  `json:"vol_exec"`
	Price   string  `json:"price"`
	OFlags  string  `json:"oflags"`
	Descr   struct {
		Pair  string `json:"pair"`
		Type  string `json:"type"`
		Price string `json:"price"`
	} `json:"descr"`
}

// GetOrder fetches order status via POST /0/private/QueryOrders.
func (c *KrakenSpotClient) GetOrder(ctx context.Context, orderID string) (OrderReceipt, error) {
	orderID = strings.TrimSpace(orderID)
	if orderID == "" {
		return OrderReceipt{}, errors.New("kraken get_order: order_id is required")
	}
	form := url.Values{}
	form.Set("txid", orderID)

	var resp krakenResponse[map[string]krakenQueryOrder]
	if err := c.doPrivatePOST(ctx, "/0/private/QueryOrders", form, &resp); err != nil {
		return OrderReceipt{}, fmt.Errorf("kraken get_order %s: %w", orderID, err)
	}
	if len(resp.Error) > 0 {
		msg := strings.Join(resp.Error, "; ")
		if isKrakenOrderNotFound(resp.Error) {
			return OrderReceipt{}, fmt.Errorf("kraken get_order %s: %w: %s", orderID, ErrOrderNotFound, msg)
		}
		return OrderReceipt{}, fmt.Errorf("kraken get_order %s: %s", orderID, msg)
	}
	ord, ok := resp.Result[orderID]
	if !ok {
		return OrderReceipt{}, fmt.Errorf("kraken get_order %s: %w", orderID, ErrOrderNotFound)
	}

	qty, err := parseFiniteNonNegativeOptional(ord.Vol)
	if err != nil {
		return OrderReceipt{}, fmt.Errorf("kraken get_order %s vol: %w", orderID, err)
	}
	filledQty, err := parseFiniteNonNegativeOptional(ord.VolExec)
	if err != nil {
		return OrderReceipt{}, fmt.Errorf("kraken get_order %s vol_exec: %w", orderID, err)
	}
	price, err := parseFiniteNonNegativeOptional(ord.Price)
	if err != nil {
		return OrderReceipt{}, fmt.Errorf("kraken get_order %s price: %w", orderID, err)
	}
	if price == 0 {
		if descrPrice, perr := parseFiniteNonNegativeOptional(ord.Descr.Price); perr != nil {
			return OrderReceipt{}, fmt.Errorf("kraken get_order %s descr.price: %w", orderID, perr)
		} else {
			price = descrPrice
		}
	}

	var submittedAt time.Time
	if !math.IsNaN(ord.OpenTm) && !math.IsInf(ord.OpenTm, 0) && ord.OpenTm > 0 {
		sec, frac := math.Modf(ord.OpenTm)
		submittedAt = time.Unix(int64(sec), int64(frac*1e9)).UTC()
	}

	return OrderReceipt{
		OrderID:     orderID,
		Symbol:      strings.ToUpper(strings.TrimSpace(ord.Descr.Pair)),
		Side:        strings.ToUpper(strings.TrimSpace(ord.Descr.Type)),
		Price:       price,
		Quantity:    qty,
		PostOnly:    hasKrakenOFlag(ord.OFlags, "post"),
		Status:      normalizeKrakenOrderStatus(ord.Status),
		FilledQty:   filledQty,
		DryRun:      false,
		SubmittedAt: submittedAt,
	}, nil
}

func isDefinitiveKrakenRejection(errs []string) bool {
	for _, e := range errs {
		s := strings.TrimSpace(e)
		if strings.HasPrefix(s, "EOrder:") || strings.HasPrefix(s, "EGeneral:Invalid arguments") {
			return true
		}
	}
	return false
}

func isKrakenOrderNotFound(errs []string) bool {
	for _, e := range errs {
		lower := strings.ToLower(strings.TrimSpace(e))
		if strings.Contains(lower, "eorder:unknown order") || strings.Contains(lower, "invalid order") {
			return true
		}
	}
	return false
}

func normalizeKrakenOrderStatus(status string) string {
	switch strings.ToLower(strings.TrimSpace(status)) {
	case "pending":
		return "PENDING"
	case "open":
		return "OPEN"
	case "closed":
		return "FILLED"
	case "canceled", "cancelled":
		return "CANCELED"
	case "expired":
		return "EXPIRED"
	default:
		return strings.ToUpper(strings.TrimSpace(status))
	}
}

func hasKrakenOFlag(oflags, flag string) bool {
	for _, part := range strings.Split(oflags, ",") {
		if strings.EqualFold(strings.TrimSpace(part), flag) {
			return true
		}
	}
	return false
}

func parseFiniteNonNegative(s string) (float64, error) {
	v, err := strconv.ParseFloat(strings.TrimSpace(s), 64)
	if err != nil {
		return 0, fmt.Errorf("invalid number %q: %w", s, err)
	}
	if math.IsNaN(v) || math.IsInf(v, 0) || v < 0 {
		return 0, fmt.Errorf("value %q must be finite and non-negative", s)
	}
	return v, nil
}

func parseFiniteNonNegativeOptional(s string) (float64, error) {
	if strings.TrimSpace(s) == "" {
		return 0, nil
	}
	return parseFiniteNonNegative(s)
}

var krakenAssetMap = map[string]string{
	"XXBT": "BTC",
	"XBT":  "BTC",
	"XETH": "ETH",
	"ZUSD": "USD",
	"XLTC": "LTC",
	"XXRP": "XRP",
	"XXLM": "XLM",
	"XXDG": "DOGE",
	"XDG":  "DOGE",
	"XXMR": "XMR",
	"XZEC": "ZEC",
	"XETC": "ETC",
	"XREP": "REP",
	"XMLN": "MLN",
	"ZEUR": "EUR",
	"ZGBP": "GBP",
	"ZCAD": "CAD",
	"ZJPY": "JPY",
	"ZAUD": "AUD",
	"ZCHF": "CHF",
}

// normalizeKrakenAsset maps legacy Kraken asset codes (e.g. XXBT, ZUSD) to canonical symbols.
func normalizeKrakenAsset(code string) string {
	c := strings.ToUpper(strings.TrimSpace(code))
	if c == "" {
		return ""
	}
	if mapped, ok := krakenAssetMap[c]; ok {
		return mapped
	}
	return c
}

// normalizeKrakenPair converts canonical spot symbols (e.g., BTC-USD, BTCUSD, ETH-USD)
// into Kraken REST pair identifiers (e.g., XBTUSD, ETHUSD) while preserving already-Kraken pairs.
func normalizeKrakenPair(symbol string) string {
	s := strings.ToUpper(strings.TrimSpace(symbol))
	if s == "" {
		return ""
	}
	// Preserve explicit Kraken-prefixed pairs (e.g., XXBTZUSD, XETHZUSD).
	if strings.HasPrefix(s, "XX") || strings.HasPrefix(s, "XETHZ") || strings.HasPrefix(s, "XLTCZ") || strings.HasPrefix(s, "XBT") {
		return strings.ReplaceAll(strings.ReplaceAll(s, "-", ""), "/", "")
	}

	var base, quote string
	if b, q, ok := strings.Cut(s, "-"); ok {
		base, quote = b, q
	} else if b, q, ok := strings.Cut(s, "/"); ok {
		base, quote = b, q
	} else {
		// No separator: rewrite known leading base tickers (e.g. BTCUSD -> XBTUSD, DOGEUSD -> XDGUSD).
		switch {
		case strings.HasPrefix(s, "BTC") && len(s) > 3:
			return "XBT" + s[3:]
		case strings.HasPrefix(s, "DOGE") && len(s) > 4:
			return "XDG" + s[4:]
		default:
			return s
		}
	}

	switch base {
	case "BTC":
		base = "XBT"
	case "DOGE":
		base = "XDG"
	}
	return base + quote
}
