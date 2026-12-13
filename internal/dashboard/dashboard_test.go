package dashboard

import (
	"bufio"
	"context"
	"encoding/json"
	"net"
	"net/http"
	"net/http/cookiejar"
	"net/http/httptest"
	"net/url"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"piquant-live/internal/cluster"
	"piquant-live/internal/discovery"
	"piquant-live/internal/paper"
	"piquant-live/internal/secrets"
)

const testToken = "test-dashboard-token"
const peerToken = "test-peer-token"

func newTestServer(t *testing.T, mod func(*Options)) *Server {
	t.Helper()
	opts := Options{
		Token:     testToken,
		PeerToken: peerToken,
		Addr:      "127.0.0.1:0",
		DataDirs:  []string{t.TempDir()},
		Role:      discovery.RoleDashboard,
		App:       "test",
	}
	if mod != nil {
		mod(&opts)
	}
	s, err := New(opts)
	if err != nil {
		t.Fatal(err)
	}
	return s
}

func get(t *testing.T, h http.Handler, method, path string, headers map[string]string, cookie *http.Cookie) *httptest.ResponseRecorder {
	t.Helper()
	req := httptest.NewRequest(method, path, nil)
	req.RemoteAddr = "192.168.1.55:4444"
	for k, v := range headers {
		req.Header.Set(k, v)
	}
	if cookie != nil {
		req.AddCookie(cookie)
	}
	rec := httptest.NewRecorder()
	h.ServeHTTP(rec, req)
	return rec
}

func TestNewRequiresToken(t *testing.T) {
	if _, err := New(Options{}); err == nil {
		t.Fatal("New started without a dashboard token")
	}
}

// Health is the only endpoint a peer may call without a token, and it must not
// disclose anything but liveness.
func TestHealthIsMinimal(t *testing.T) {
	s := newTestServer(t, nil)
	rec := get(t, s.Handler(), http.MethodGet, "/api/health", nil, nil)
	if rec.Code != http.StatusOK {
		t.Fatalf("health = %d", rec.Code)
	}
	var body map[string]any
	if err := json.Unmarshal(rec.Body.Bytes(), &body); err != nil {
		t.Fatal(err)
	}
	if body["ok"] != true || body["role"] != "dashboard" {
		t.Fatalf("health body = %v", body)
	}
	for _, forbidden := range []string{"host", "proc", "peers", "jobs", "token", "instance"} {
		if _, ok := body[forbidden]; ok {
			t.Fatalf("health disclosed %q", forbidden)
		}
	}
}

func TestStatusRequiresAuth(t *testing.T) {
	s := newTestServer(t, nil)
	h := s.Handler()
	if rec := get(t, h, http.MethodGet, "/api/status", nil, nil); rec.Code != http.StatusUnauthorized {
		t.Fatalf("unauthenticated status = %d", rec.Code)
	}
	if rec := get(t, h, http.MethodGet, "/api/status", map[string]string{"Authorization": "Bearer wrong"}, nil); rec.Code != http.StatusUnauthorized {
		t.Fatalf("wrong bearer = %d", rec.Code)
	}
	rec := get(t, h, http.MethodGet, "/api/status", map[string]string{"Authorization": "Bearer " + peerToken}, nil)
	if rec.Code != http.StatusOK {
		t.Fatalf("peer bearer = %d", rec.Code)
	}
	var st Status
	if err := json.Unmarshal(rec.Body.Bytes(), &st); err != nil {
		t.Fatal(err)
	}
	if st.Role != discovery.RoleDashboard || st.Host.CPUs == 0 || st.V != Version {
		t.Fatalf("status = %+v", st)
	}
	if len(st.Checks) == 0 {
		t.Fatal("status has no setup checks")
	}
}

// A browser session must be issued only for the dashboard token, and must not
// be issued for the peer token.
func TestLoginFlow(t *testing.T) {
	s := newTestServer(t, nil)
	h := s.Handler()

	post := func(token string) *httptest.ResponseRecorder {
		req := httptest.NewRequest(http.MethodPost, "/login?token="+url.QueryEscape(token), nil)
		req.RemoteAddr = "192.168.1.60:1000"
		rec := httptest.NewRecorder()
		h.ServeHTTP(rec, req)
		return rec
	}

	bad := post("wrong")
	if bad.Code != http.StatusSeeOther || !strings.Contains(bad.Header().Get("Location"), "error=1") {
		t.Fatalf("bad login = %d %q", bad.Code, bad.Header().Get("Location"))
	}
	if c := bad.Result().Cookies(); len(c) != 0 {
		t.Fatalf("bad login set a cookie: %v", c)
	}

	good := post(testToken)
	if good.Code != http.StatusSeeOther {
		t.Fatalf("good login = %d", good.Code)
	}
	cookies := good.Result().Cookies()
	if len(cookies) != 1 || cookies[0].Name != sessionCookie || !cookies[0].HttpOnly {
		t.Fatalf("login cookies = %v", cookies)
	}
	if cookies[0].SameSite != http.SameSiteStrictMode {
		t.Fatalf("session cookie SameSite = %v", cookies[0].SameSite)
	}

	rec := get(t, h, http.MethodGet, "/api/status", nil, cookies[0])
	if rec.Code != http.StatusOK {
		t.Fatalf("status with session = %d", rec.Code)
	}

	// Logout invalidates the session immediately.
	req := httptest.NewRequest(http.MethodGet, "/logout", nil)
	req.AddCookie(cookies[0])
	out := httptest.NewRecorder()
	h.ServeHTTP(out, req)
	if rec := get(t, h, http.MethodGet, "/api/status", nil, cookies[0]); rec.Code != http.StatusUnauthorized {
		t.Fatalf("status after logout = %d", rec.Code)
	}
}

// The peer token must not open the browser interface, and the dashboard token
// must not authenticate a machine call.
func TestTokensAreNotInterchangeable(t *testing.T) {
	s := newTestServer(t, nil)
	h := s.Handler()
	if rec := get(t, h, http.MethodGet, "/api/status", map[string]string{"Authorization": "Bearer " + testToken}, nil); rec.Code != http.StatusUnauthorized {
		t.Fatalf("dashboard token accepted as a peer: %d", rec.Code)
	}
	req := httptest.NewRequest(http.MethodPost, "/login?token="+url.QueryEscape(peerToken), nil)
	rec := httptest.NewRecorder()
	h.ServeHTTP(rec, req)
	if c := rec.Result().Cookies(); len(c) != 0 {
		t.Fatal("peer token minted a browser session")
	}
}

// A token in the URL lands in tunnel and browser logs, so it must not authorize a write.
func TestPeerTokenInQueryRejected(t *testing.T) {
	h := newTestServer(t, nil).Handler()
	if rec := get(t, h, http.MethodPost, "/api/news/ingest?token="+url.QueryEscape(peerToken), nil, nil); rec.Code != http.StatusUnauthorized {
		t.Fatalf("query token accepted: %d", rec.Code)
	}
}

func TestLoginRateLimited(t *testing.T) {
	s := newTestServer(t, nil)
	h := s.Handler()
	post := func() int {
		req := httptest.NewRequest(http.MethodPost, "/login?token=guess", nil)
		req.RemoteAddr = "10.9.9.9:1234"
		rec := httptest.NewRecorder()
		h.ServeHTTP(rec, req)
		return rec.Code
	}
	for i := 0; i < 5; i++ {
		if code := post(); code != http.StatusSeeOther {
			t.Fatalf("attempt %d = %d", i, code)
		}
	}
	if code := post(); code != http.StatusTooManyRequests {
		t.Fatalf("sixth attempt = %d, want 429", code)
	}
	// A different address is unaffected.
	req := httptest.NewRequest(http.MethodPost, "/login?token=guess", nil)
	req.RemoteAddr = "10.9.9.10:1234"
	rec := httptest.NewRecorder()
	h.ServeHTTP(rec, req)
	if rec.Code != http.StatusSeeOther {
		t.Fatalf("other address = %d", rec.Code)
	}
}

// The log viewer must only serve files it was configured with, must redact
// secrets, and must not be usable to read arbitrary paths.
func TestLogViewer(t *testing.T) {
	dir := t.TempDir()
	logPath := filepath.Join(dir, "piquant.log")
	body := strings.Join([]string{
		"2026-11-02 INFO engine started",
		"2026-11-02 WARN dataset timestamp gap detected",
		"2026-11-02 ERROR connect failed with token tok-abcdef",
		"2026-11-02 INFO replay finished",
	}, "\n") + "\n"
	if err := os.WriteFile(logPath, []byte(body), 0o600); err != nil {
		t.Fatal(err)
	}
	secretsDir := t.TempDir()
	store, _, err := secrets.Open(filepath.Join(secretsDir, "secrets"))
	if err != nil {
		t.Fatal(err)
	}
	if err := store.Set("test_token", "tok-abcdef"); err != nil {
		t.Fatal(err)
	}

	s := newTestServer(t, func(o *Options) {
		o.LogFiles = []string{logPath}
		o.Keys = store
	})
	h := s.Handler()
	auth := map[string]string{"Authorization": "Bearer " + peerToken}

	rec := get(t, h, http.MethodGet, "/api/logs?tail=10", auth, nil)
	if rec.Code != http.StatusOK {
		t.Fatalf("logs = %d", rec.Code)
	}
	if strings.Contains(rec.Body.String(), "tok-abcdef") {
		t.Fatal("log response leaked a stored secret")
	}
	var resp LogResponse
	if err := json.Unmarshal(rec.Body.Bytes(), &resp); err != nil {
		t.Fatal(err)
	}
	if resp.Matched != 4 || len(resp.Lines) != 4 || resp.Scanned != 4 {
		t.Fatalf("logs = %+v", resp)
	}
	if resp.Lines[2].Level != "ERROR" || resp.Lines[1].Level != "WARN" {
		t.Fatalf("levels = %q %q", resp.Lines[1].Level, resp.Lines[2].Level)
	}

	// Filtering by level and text.
	rec = get(t, h, http.MethodGet, "/api/logs?tail=10&level=WARN", auth, nil)
	_ = json.Unmarshal(rec.Body.Bytes(), &resp)
	if resp.Matched != 1 || resp.Lines[0].Level != "WARN" {
		t.Fatalf("level filter = %+v", resp)
	}
	rec = get(t, h, http.MethodGet, "/api/logs?tail=1&q=replay", auth, nil)
	_ = json.Unmarshal(rec.Body.Bytes(), &resp)
	if len(resp.Lines) != 1 || !strings.Contains(resp.Lines[0].Text, "replay finished") {
		t.Fatalf("text+tail filter = %+v", resp)
	}

	// A path outside the configured list is refused, including traversal.
	for _, name := range []string{"../etc/passwd", "/etc/passwd", "secrets"} {
		rec := get(t, h, http.MethodGet, "/api/logs?file="+url.QueryEscape(name), auth, nil)
		if rec.Code != http.StatusBadRequest {
			t.Fatalf("file %q = %d, want 400", name, rec.Code)
		}
	}
	if rec := get(t, h, http.MethodGet, "/api/logs", nil, nil); rec.Code != http.StatusUnauthorized {
		t.Fatalf("unauthenticated logs = %d", rec.Code)
	}
}

func TestLogLineLevel(t *testing.T) {
	for _, tc := range []struct{ in, want string }{
		{"2026-11-02T10:00:00Z level=warn msg", "WARN"},
		{"[ERROR] boom", "ERROR"},
		{"2026 INFO started", "INFO"},
		{"WARN: slow", "WARN"},
		{"plain text", ""},
	} {
		if got := lineLevel(tc.in); got != tc.want {
			t.Fatalf("lineLevel(%q) = %q, want %q", tc.in, got, tc.want)
		}
	}
}

func TestIndexServesLoginThenPanel(t *testing.T) {
	s := newTestServer(t, nil)
	h := s.Handler()
	rec := get(t, h, http.MethodGet, "/", nil, nil)
	if rec.Code != http.StatusOK || !strings.Contains(rec.Body.String(), "Dashboard token") {
		t.Fatalf("index without a session = %d", rec.Code)
	}
	if rec := get(t, h, http.MethodGet, "/nope", nil, nil); rec.Code != http.StatusNotFound {
		t.Fatalf("unknown path = %d", rec.Code)
	}
	// The panel itself is a constant, so check it is served and names no
	// external origin.
	for _, bad := range []string{"http://", "https://", "cdn.", "//unpkg"} {
		if strings.Contains(indexHTML, bad) {
			t.Fatalf("panel references an external origin (%q)", bad)
		}
	}
	if !strings.Contains(indexHTML, "/api/events") || !strings.Contains(indexHTML, "/api/logs") {
		t.Fatal("panel does not use the streaming and log endpoints")
	}
}

func TestSecurityHeaders(t *testing.T) {
	s := newTestServer(t, nil)
	rec := get(t, s.Handler(), http.MethodGet, "/api/health", nil, nil)
	for _, h := range []string{"Content-Security-Policy", "X-Frame-Options", "X-Content-Type-Options", "Referrer-Policy"} {
		if rec.Header().Get(h) == "" {
			t.Fatalf("missing header %s", h)
		}
	}
	if csp := rec.Header().Get("Content-Security-Policy"); strings.Contains(csp, "script-src 'self' 'unsafe-eval'") {
		t.Fatalf("unexpected CSP %q", csp)
	}
}

// Status must reflect a peer learned by discovery and mark it live only when the
// peer's health endpoint answers.
func TestStatusIncludesProbedPeer(t *testing.T) {
	peerSrv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("Authorization") != "Bearer "+peerToken {
			w.WriteHeader(http.StatusUnauthorized)
			return
		}
		writeJSON(w, http.StatusOK, map[string]any{"ok": true})
	}))
	defer peerSrv.Close()
	u, _ := url.Parse(peerSrv.URL)
	host, portStr, _ := net.SplitHostPort(u.Host)
	var port int
	for _, c := range portStr {
		port = port*10 + int(c-'0')
	}

	br := &discovery.Browser{TTL: time.Minute}
	beacon := discovery.Beacon{
		V: discovery.Version, Role: discovery.RoleEngine, ID: "peer-1", Name: "piquant-rpi5",
		Port: port, Addr: host,
	}
	// Seed the peer through the public API by sending it over a socket, so the
	// test does not depend on unexported internals.
	send, err := net.ListenUDP("udp4", &net.UDPAddr{IP: net.IPv4(127, 0, 0, 1)})
	if err != nil {
		t.Fatal(err)
	}
	defer send.Close()
	recv, err := net.ListenUDP("udp4", &net.UDPAddr{IP: net.IPv4(127, 0, 0, 1)})
	if err != nil {
		t.Fatal(err)
	}
	br.Conn = recv
	br.Token = peerToken
	if err := br.Listen(); err != nil {
		t.Fatal(err)
	}
	defer br.Close()
	payload, err := discovery.Encode(beacon, peerToken)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := send.WriteToUDP(payload, recv.LocalAddr().(*net.UDPAddr)); err != nil {
		t.Fatal(err)
	}
	for i := 0; i < 100; i++ {
		if _, ok := br.Best(discovery.RoleEngine); ok {
			break
		}
		time.Sleep(10 * time.Millisecond)
	}

	s := newTestServer(t, func(o *Options) { o.Discover = br })
	rec := get(t, s.Handler(), http.MethodGet, "/api/status", map[string]string{"Authorization": "Bearer " + peerToken}, nil)
	var st Status
	if err := json.Unmarshal(rec.Body.Bytes(), &st); err != nil {
		t.Fatal(err)
	}
	if len(st.Peers) != 1 {
		t.Fatalf("peers = %+v", st.Peers)
	}
	p := st.Peers[0]
	if p.Role != discovery.RoleEngine || !p.Auth || !p.Live || p.Error != "" {
		t.Fatalf("peer = %+v", p)
	}
	var found bool
	for _, c := range st.Checks {
		if c.Name == "research engine reachable" && c.OK {
			found = true
		}
	}
	if !found {
		t.Fatalf("checks do not report a reachable engine: %+v", st.Checks)
	}
}

// A peer that broadcasts but does not answer health must not be shown as live.
func TestBeaconOnlyPeerIsNotLive(t *testing.T) {
	br := &discovery.Browser{TTL: time.Minute}
	beacon := discovery.Beacon{V: discovery.Version, Role: discovery.RoleEngine, ID: "dead", Name: "gone", Port: 9, Addr: "127.0.0.1"}
	send, _ := net.ListenUDP("udp4", &net.UDPAddr{IP: net.IPv4(127, 0, 0, 1)})
	defer send.Close()
	recv, _ := net.ListenUDP("udp4", &net.UDPAddr{IP: net.IPv4(127, 0, 0, 1)})
	br.Conn = recv
	if err := br.Listen(); err != nil {
		t.Fatal(err)
	}
	defer br.Close()
	payload, _ := discovery.Encode(beacon, "")
	send.WriteToUDP(payload, recv.LocalAddr().(*net.UDPAddr))
	for i := 0; i < 100; i++ {
		if _, ok := br.Best(discovery.RoleEngine); ok {
			break
		}
		time.Sleep(10 * time.Millisecond)
	}
	s := newTestServer(t, func(o *Options) {
		o.Discover = br
		o.ProbeTimeout = 300 * time.Millisecond
	})
	st := s.Status(context.Background())
	if len(st.Peers) != 1 {
		t.Fatalf("peers = %+v", st.Peers)
	}
	if st.Peers[0].Live || st.Peers[0].Error == "" {
		t.Fatalf("beacon-only peer reported live: %+v", st.Peers[0])
	}
}

// The SSE stream must deliver a status event promptly and end when the client
// goes away.
func TestEventStream(t *testing.T) {
	s := newTestServer(t, nil)
	srv := httptest.NewServer(s.Handler())
	defer srv.Close()

	jar, _ := cookiejar.New(nil)
	client := &http.Client{Jar: jar}
	// Log in first so the cookie is in the jar.
	resp, err := client.PostForm(srv.URL+"/login", url.Values{"token": {testToken}})
	if err != nil {
		t.Fatal(err)
	}
	resp.Body.Close()

	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	req, _ := http.NewRequestWithContext(ctx, http.MethodGet, srv.URL+"/api/events", nil)
	stream, err := client.Do(req)
	if err != nil {
		t.Fatal(err)
	}
	defer stream.Body.Close()
	if ct := stream.Header.Get("Content-Type"); !strings.HasPrefix(ct, "text/event-stream") {
		t.Fatalf("content type = %q", ct)
	}
	br := bufio.NewReader(stream.Body)
	var first, data string
	for {
		line, err := br.ReadString('\n')
		if err != nil {
			t.Fatalf("stream ended early after %q: %v", first, err)
		}
		if line == "\n" {
			break
		}
		switch {
		case first == "" && strings.HasPrefix(line, "event: "):
			first = strings.TrimRight(line, "\r\n")
		case strings.HasPrefix(line, "data: "):
			data = strings.TrimPrefix(strings.TrimRight(line, "\r\n"), "data: ")
		}
	}
	if first != "event: status" {
		t.Fatalf("first event = %q", first)
	}
	var st Status
	if err := json.Unmarshal([]byte(data), &st); err != nil {
		t.Fatalf("stream data is not a status document: %v", err)
	}
	if st.V != Version || st.Host.CPUs == 0 {
		t.Fatalf("streamed status = %+v", st)
	}
}

func TestHumanBytes(t *testing.T) {
	for _, tc := range []struct {
		in   uint64
		want string
	}{{0, "0 B"}, {512, "512 B"}, {1024, "1.0 KiB"}, {8 << 30, "8.0 GiB"}} {
		if got := humanBytes(tc.in); got != tc.want {
			t.Fatalf("humanBytes(%d) = %q, want %q", tc.in, got, tc.want)
		}
	}
}

func TestClientIP(t *testing.T) {
	req := httptest.NewRequest(http.MethodGet, "/", nil)
	req.RemoteAddr = "10.0.0.5:5555"
	if got := clientIP(false, req); got != "10.0.0.5" {
		t.Fatalf("clientIP = %q", got)
	}
	req.Header.Set("X-Forwarded-For", "203.0.113.9, 10.0.0.1")
	if got := clientIP(false, req); got != "10.0.0.5" {
		t.Fatalf("clientIP trusted a spoofed header: %q", got)
	}
	if got := clientIP(true, req); got != "203.0.113.9" {
		t.Fatalf("clientIP with a proxy = %q", got)
	}
}

func TestPaperDryRunEndpoint(t *testing.T) {
	srv := newTestServer(t, nil)
	h := srv.Handler()

	if rec := get(t, h, http.MethodGet, "/api/paper/dryrun", nil, nil); rec.Code != http.StatusUnauthorized {
		t.Fatalf("unauthenticated /api/paper/dryrun code = %d, want 401", rec.Code)
	}

	recAuth := get(t, h, http.MethodGet, "/api/paper/dryrun", map[string]string{"Authorization": "Bearer " + peerToken}, nil)
	if recAuth.Code != http.StatusOK {
		t.Fatalf("authenticated /api/paper/dryrun code = %d, want 200", recAuth.Code)
	}

	var res map[string]any
	if err := json.Unmarshal(recAuth.Body.Bytes(), &res); err != nil {
		t.Fatalf("failed to decode JSON response: %v", err)
	}
	if res["status"] != "active" {
		t.Errorf("expected status 'active', got %v", res["status"])
	}
	st, ok := res["state"].(map[string]any)
	if !ok {
		t.Fatalf("expected state object in response")
	}
	for _, k := range []string{"initial_capital", "equity", "realized_pnl", "total_trades"} {
		if st[k] != 0.0 {
			t.Errorf("no paper state on disk, but %s = %v", k, st[k])
		}
	}
	if _, ok := res["tearsheet"].(map[string]any); !ok {
		t.Errorf("expected tearsheet object in /api/paper/dryrun response")
	}
	if _, ok := res["watchdog"]; ok {
		t.Errorf("no engine is attached, so no watchdog verdict may be shown")
	}
}

func TestWatchdogFollowsTheFeed(t *testing.T) {
	cfg := paper.DefaultDryRunConfig(t.TempDir())
	cfg.MaxDrawdownPct = 40
	eng, err := paper.NewDryRunEngine(cfg, nil, nil)
	if err != nil {
		t.Fatal(err)
	}
	s := newTestServer(t, func(o *Options) { o.DryRun = eng })
	var res struct {
		State    paper.DryRunState    `json:"state"`
		Watchdog paper.WatchdogReport `json:"watchdog"`
	}
	rec := get(t, s.Handler(), http.MethodGet, "/api/paper/dryrun", map[string]string{"Authorization": "Bearer " + peerToken}, nil)
	if err := json.Unmarshal(rec.Body.Bytes(), &res); err != nil {
		t.Fatal(err)
	}
	if res.Watchdog.State != paper.WatchdogHaltedStaleFeed || res.State.MaxDrawdownLimitPct != 40 {
		t.Fatalf("no feed and a 40 %% limit, got %+v limit %v", res.Watchdog, res.State.MaxDrawdownLimitPct)
	}
	now := time.Now()
	if got := s.watchdogReport(now, now.Add(-50*time.Millisecond).UnixNano()).State; got != paper.WatchdogNominal {
		t.Fatalf("fresh feed: %s", got)
	}
	if got := s.watchdogReport(now, now.Add(-3*time.Second).UnixNano()).State; got != paper.WatchdogHaltedStaleFeed {
		t.Fatalf("3 s old feed: %s", got)
	}
}

func TestPWAManifestIconAndTearSheetEndpoints(t *testing.T) {
	srv := newTestServer(t, nil)
	h := srv.Handler()

	// 1. GET /manifest.json
	recManifest := get(t, h, http.MethodGet, "/manifest.json", nil, nil)
	if recManifest.Code != http.StatusOK {
		t.Fatalf("/manifest.json status = %d, want 200", recManifest.Code)
	}
	var manifest map[string]any
	if err := json.Unmarshal(recManifest.Body.Bytes(), &manifest); err != nil {
		t.Fatalf("invalid /manifest.json JSON: %v", err)
	}
	if manifest["name"] != "PiQuant Live" || manifest["short_name"] != "PiQuant" || manifest["display"] != "standalone" {
		t.Errorf("unexpected manifest metadata: %+v", manifest)
	}

	// 2. GET /icon.svg
	recIcon := get(t, h, http.MethodGet, "/icon.svg", nil, nil)
	if recIcon.Code != http.StatusOK {
		t.Fatalf("/icon.svg status = %d, want 200", recIcon.Code)
	}
	if !strings.Contains(recIcon.Header().Get("Content-Type"), "image/svg+xml") {
		t.Errorf("expected Content-Type image/svg+xml, got %q", recIcon.Header().Get("Content-Type"))
	}
	if !strings.Contains(recIcon.Body.String(), "<svg") {
		t.Errorf("expected SVG payload in /icon.svg")
	}

	// 3. GET /api/paper/tearsheet
	if recUnauth := get(t, h, http.MethodGet, "/api/paper/tearsheet", nil, nil); recUnauth.Code != http.StatusUnauthorized {
		t.Fatalf("unauthenticated /api/paper/tearsheet = %d, want 401", recUnauth.Code)
	}
	recTS := get(t, h, http.MethodGet, "/api/paper/tearsheet", map[string]string{"Authorization": "Bearer " + peerToken}, nil)
	if recTS.Code != http.StatusOK {
		t.Fatalf("authenticated /api/paper/tearsheet = %d, want 200", recTS.Code)
	}
	var tsBody map[string]any
	if err := json.Unmarshal(recTS.Body.Bytes(), &tsBody); err != nil {
		t.Fatalf("failed to decode /api/paper/tearsheet: %v", err)
	}
	if _, ok := tsBody["tearsheet"].(map[string]any); !ok {
		t.Errorf("expected tearsheet field in /api/paper/tearsheet")
	}
}

func TestRemovedDeadPaperEndpoints(t *testing.T) {
	s := newTestServer(t, nil)
	authHdr := map[string]string{"Authorization": "Bearer " + peerToken}

	for _, path := range []string{"/api/paper/reports", "/api/paper/reports/latest", "/api/paper/cloud-optimizer", "/api/paper/recent-windows", "/api/paper/blotter", "/api/paper/historical-sim"} {
		rec := get(t, s.Handler(), http.MethodGet, path, authHdr, nil)
		if rec.Code != http.StatusNotFound {
			t.Fatalf("%s status = %d, want 404", path, rec.Code)
		}
	}
	for _, banned := range []string{"|| 1000", "~750 ev/s", "Binance WebSocket Live", "BINANCE WEBSOCKET LIVE", "cloudOptStatusPill", "benchWeekProfit", "selectEvaluationWindow", "167,120.90", "4,213,161", "projMonthlyGain", "2.00% Limit", "143.8", "49999.75", "1,002.48", "Apply &amp; Rebalance"} {
		if strings.Contains(indexHTML, banned) {
			t.Fatalf("indexHTML still contains removed/hardcoded UI literal %q", banned)
		}
	}
}

func TestClusterTopology(t *testing.T) {
	s := newTestServer(t, nil)
	authHdr := map[string]string{"Authorization": "Bearer " + peerToken}

	// 1. Initial Standalone Pi 5 Failover state (no peer connected)
	rec := get(t, s.Handler(), http.MethodGet, "/api/cluster/topology", authHdr, nil)
	if rec.Code != http.StatusOK {
		t.Fatalf("GET /api/cluster/topology returned status %d: %s", rec.Code, rec.Body.String())
	}
	var topo map[string]any
	if err := json.Unmarshal(rec.Body.Bytes(), &topo); err != nil {
		t.Fatalf("failed to parse /api/cluster/topology: %v", err)
	}
	if proto, ok := topo["link_protocol"].(string); !ok || proto != "none" {
		t.Fatalf("expected link_protocol 'none', got %v", topo["link_protocol"])
	}
	if mode, ok := topo["delegation_mode"].(string); !ok || mode != "STANDALONE_PI5_FAILOVER" {
		t.Fatalf("expected initial mode 'STANDALONE_PI5_FAILOVER', got %v", mode)
	}

	if topo["rtt_micros"] != 0.0 || topo["pi5_node"].(map[string]any)["temp_c"] != nil {
		t.Fatalf("nothing measured yet, but got %v", topo)
	}

	// 2. Connect Pi 3B peer and verify transition to COOPERATIVE_DUAL_PI
	s.Delegator().UpdateNodeState(cluster.TargetPi3B, cluster.NodeHealth{
		Online:      true,
		CPUPermille: 300,
		MemAvailMB:  500,
		TempDeciC:   520,
	})
	s.Delegator().UpdateLinkStats(850.0, 35.0, true)

	recCoop := get(t, s.Handler(), http.MethodGet, "/api/cluster/topology", authHdr, nil)
	if recCoop.Code != http.StatusOK {
		t.Fatalf("GET /api/cluster/topology status = %d", recCoop.Code)
	}
	var topoCoop map[string]any
	if err := json.Unmarshal(recCoop.Body.Bytes(), &topoCoop); err != nil {
		t.Fatalf("failed to parse cooperative topology: %v", err)
	}
	if mode, ok := topoCoop["delegation_mode"].(string); !ok || mode != "COOPERATIVE_DUAL_PI" {
		t.Fatalf("expected cooperative mode, got %v", mode)
	}
	pi5Tasks, ok1 := topoCoop["pi5_tasks"].([]any)
	pi3bTasks, ok2 := topoCoop["pi3b_delegated_tasks"].([]any)
	if !ok1 || !ok2 || len(pi5Tasks) != 5 || len(pi3bTasks) != 5 {
		t.Fatalf("expected 5 Pi5 tasks and 5 Pi3B tasks, got %v and %v", topoCoop["pi5_tasks"], topoCoop["pi3b_delegated_tasks"])
	}
}

func TestTickSimEndpoint(t *testing.T) {
	s := newTestServer(t, nil)

	// 1. Unauthenticated request should be rejected
	rec401 := get(t, s.Handler(), http.MethodGet, "/api/paper/tick-sim", nil, nil)
	if rec401.Code != http.StatusUnauthorized {
		t.Fatalf("expected 401 for unauthenticated GET /api/paper/tick-sim, got %d", rec401.Code)
	}

	// 2. Authenticated request
	authHdr := map[string]string{"Authorization": "Bearer " + peerToken}
	rec200 := get(t, s.Handler(), http.MethodGet, "/api/paper/tick-sim", authHdr, nil)
	if rec200.Code != http.StatusOK {
		t.Fatalf("GET /api/paper/tick-sim status = %d: %s", rec200.Code, rec200.Body.String())
	}

	var payload map[string]any
	if err := json.Unmarshal(rec200.Body.Bytes(), &payload); err != nil {
		t.Fatalf("failed to decode tick sim JSON: %v", err)
	}

	sym, _ := payload["symbol"].(string)
	if sym != "BTCUSDT" && sym != "ETHUSDT" {
		t.Errorf("expected symbol BTCUSDT or ETHUSDT, got %v", payload["symbol"])
	}
	if _, ok := payload["final_equity"].(float64); !ok {
		t.Errorf("expected final_equity in payload")
	}
	if _, ok := payload["monthly_breakdown"].([]any); !ok {
		t.Errorf("expected monthly_breakdown in payload")
	}
}

func TestTaxEndpointsAndForm8949Export(t *testing.T) {
	s := newTestServer(t, nil)

	// 1. Unauthenticated request to /api/tax should return 401
	rec401 := get(t, s.Handler(), http.MethodGet, "/api/tax", nil, nil)
	if rec401.Code != http.StatusUnauthorized {
		t.Fatalf("expected 401 for unauthenticated GET /api/tax, got %d", rec401.Code)
	}

	// 2. Authenticated request to /api/tax should return 200 with valid TaxSummary JSON
	authHdr := map[string]string{"Authorization": "Bearer " + peerToken}
	rec200 := get(t, s.Handler(), http.MethodGet, "/api/tax?year=2026", authHdr, nil)
	if rec200.Code != http.StatusOK {
		t.Fatalf("GET /api/tax status = %d: %s", rec200.Code, rec200.Body.String())
	}

	var summary map[string]any
	if err := json.Unmarshal(rec200.Body.Bytes(), &summary); err != nil {
		t.Fatalf("failed to decode tax JSON: %v", err)
	}
	if yr, ok := summary["tax_year"].(float64); !ok || int(yr) != 2026 {
		t.Errorf("expected tax_year 2026, got %v", summary["tax_year"])
	}
	if _, ok := summary["quarterly_schedule"].([]any); !ok {
		t.Errorf("expected quarterly_schedule in payload")
	}

	// 3. Authenticated request to /api/tax/export.csv should return CSV file
	recCSV := get(t, s.Handler(), http.MethodGet, "/api/tax/export.csv?year=2026", authHdr, nil)
	if recCSV.Code != http.StatusOK {
		t.Fatalf("GET /api/tax/export.csv status = %d: %s", recCSV.Code, recCSV.Body.String())
	}
	ct := recCSV.Header().Get("Content-Type")
	if !strings.Contains(ct, "text/csv") {
		t.Errorf("expected text/csv Content-Type, got %s", ct)
	}
	cd := recCSV.Header().Get("Content-Disposition")
	if !strings.Contains(cd, "IRS_Form_8949_2026.csv") {
		t.Errorf("expected attachment header with IRS_Form_8949_2026.csv, got %s", cd)
	}
	if !strings.Contains(recCSV.Body.String(), "Description of Property") {
		t.Errorf("expected CSV header row in body")
	}

	// 4. GET /tax authenticated serves the full web dashboard tax view
	recHTML := get(t, s.Handler(), http.MethodGet, "/tax", authHdr, nil)
	if recHTML.Code != http.StatusOK {
		t.Fatalf("GET /tax status = %d: %s", recHTML.Code, recHTML.Body.String())
	}
	if !strings.Contains(recHTML.Body.String(), "PiQuant Crypto Tax Accounting") {
		t.Errorf("expected 'PiQuant Crypto Tax Accounting' in HTML body")
	}
}

func TestPaperMFTEndpoints(t *testing.T) {
	srv := newTestServer(t, nil)
	h := srv.Handler()

	// 1. Unauthenticated request must return 401
	if rec := get(t, h, http.MethodGet, "/api/paper/mft", nil, nil); rec.Code != http.StatusUnauthorized {
		t.Fatalf("unauthenticated /api/paper/mft code = %d, want 401", rec.Code)
	}
	if rec := get(t, h, http.MethodGet, "/api/debug", nil, nil); rec.Code != http.StatusUnauthorized {
		t.Fatalf("unauthenticated /api/debug code = %d, want 401", rec.Code)
	}

	// 2. Authenticated request to /api/paper/mft
	authHdr := map[string]string{"Authorization": "Bearer " + peerToken}
	recMFT := get(t, h, http.MethodGet, "/api/paper/mft", authHdr, nil)
	if recMFT.Code != http.StatusOK {
		t.Fatalf("authenticated /api/paper/mft code = %d, want 200", recMFT.Code)
	}

	var resMFT map[string]any
	if err := json.Unmarshal(recMFT.Body.Bytes(), &resMFT); err != nil {
		t.Fatalf("failed to decode JSON response: %v", err)
	}
	if resMFT["status"] != "ok" {
		t.Errorf("expected status 'ok', got %v", resMFT["status"])
	}
	if _, ok := resMFT["timestamp"]; !ok {
		t.Errorf("expected timestamp in /api/paper/mft response")
	}

	// 3. Authenticated request to /api/debug
	recDebug := get(t, h, http.MethodGet, "/api/debug", authHdr, nil)
	if recDebug.Code != http.StatusOK {
		t.Fatalf("authenticated /api/debug code = %d, want 200", recDebug.Code)
	}
}

func TestUIModeAndLogsContract(t *testing.T) {
	if strings.Contains(indexHTML, `data.lines.join("\n")`) {
		t.Fatal("loadLogs still joins raw LogLine objects instead of extracting .text")
	}
	if !strings.Contains(indexHTML, "l && l.text != null ? l.text") {
		t.Fatal("loadLogs does not map LogLine.text before joining")
	}
	if strings.Contains(indexHTML, `"standard"`) {
		t.Fatal(`UI still references invalid "standard" mode value instead of "simple"`)
	}
	if !strings.Contains(indexHTML, `(state.mode === "advanced") ? "simple" : "advanced"`) {
		t.Fatal(`#btnToggleMode does not toggle between "simple" and "advanced"`)
	}

	s := newTestServer(t, nil)
	if got := s.Mode(); got != "simple" {
		t.Fatalf("initial Mode() = %q, want simple", got)
	}
	h := s.Handler()

	for _, tc := range []struct {
		body string
		want string
	}{
		{body: `{"mode":"advanced"}`, want: "advanced"},
		{body: `{"mode":"simple"}`, want: "simple"},
	} {
		req := httptest.NewRequest(http.MethodPost, "/api/mode", strings.NewReader(tc.body))
		req.RemoteAddr = "192.168.1.55:4444"
		req.Header.Set("Authorization", "Bearer "+peerToken)
		req.Header.Set("Content-Type", "application/json")
		rec := httptest.NewRecorder()
		h.ServeHTTP(rec, req)
		if rec.Code != http.StatusOK {
			t.Fatalf("POST /api/mode %s = %d: %s", tc.want, rec.Code, rec.Body.String())
		}
		if got := s.Mode(); got != tc.want {
			t.Fatalf("Mode() after %s = %q, want %q", tc.want, got, tc.want)
		}
	}
}

func TestProxyToEngineClientTimeoutAndContext(t *testing.T) {
	s := newTestServer(t, nil)
	if s.proxyClient == nil {
		t.Fatal("proxyClient is nil")
	}
	if s.proxyClient.Timeout != 0 {
		t.Fatalf("proxyClient.Timeout = %v, want 0 (no 10s cap)", s.proxyClient.Timeout)
	}
	if s.httpClient == nil || s.httpClient.Timeout != 10*time.Second {
		t.Fatalf("httpClient.Timeout = %v, want 10s", s.httpClient)
	}

	peerSrv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/api/slow" {
			select {
			case <-time.After(150 * time.Millisecond):
				writeJSON(w, http.StatusOK, map[string]any{"proxied": true})
			case <-r.Context().Done():
				return
			}
			return
		}
		writeJSON(w, http.StatusOK, map[string]any{"ok": true})
	}))
	defer peerSrv.Close()

	u, _ := url.Parse(peerSrv.URL)
	host, portStr, _ := net.SplitHostPort(u.Host)
	var port int
	for _, c := range portStr {
		port = port*10 + int(c-'0')
	}

	br := &discovery.Browser{TTL: time.Minute}
	send, err := net.ListenUDP("udp4", &net.UDPAddr{IP: net.IPv4(127, 0, 0, 1)})
	if err != nil {
		t.Fatal(err)
	}
	defer send.Close()
	recv, err := net.ListenUDP("udp4", &net.UDPAddr{IP: net.IPv4(127, 0, 0, 1)})
	if err != nil {
		t.Fatal(err)
	}
	br.Conn = recv
	br.Token = peerToken
	if err := br.Listen(); err != nil {
		t.Fatal(err)
	}
	defer br.Close()

	payload, err := discovery.Encode(discovery.Beacon{
		V: discovery.Version, Role: discovery.RoleEngine, ID: "peer-proxy", Name: "piquant-rpi5",
		Port: port, Addr: host,
	}, peerToken)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := send.WriteToUDP(payload, recv.LocalAddr().(*net.UDPAddr)); err != nil {
		t.Fatal(err)
	}
	for i := 0; i < 100; i++ {
		if _, ok := br.Best(discovery.RoleEngine); ok {
			break
		}
		time.Sleep(10 * time.Millisecond)
	}

	proxySrv := newTestServer(t, func(o *Options) { o.Discover = br })
	// Set a tight httpClient.Timeout to prove proxyToEngine uses proxyClient, not httpClient.
	proxySrv.httpClient.Timeout = 20 * time.Millisecond

	req := httptest.NewRequest(http.MethodPost, "/api/slow", nil)
	rec := httptest.NewRecorder()
	if !proxySrv.proxyToEngine(rec, req) {
		t.Fatal("proxyToEngine returned false; expected it to succeed using proxyClient without httpClient's timeout")
	}
	if rec.Code != http.StatusOK || !strings.Contains(rec.Body.String(), `"proxied":true`) {
		t.Fatalf("unexpected proxy response: %d %s", rec.Code, rec.Body.String())
	}

	// Verify proxyToEngine respects r.Context() cancellation.
	ctx, cancel := context.WithTimeout(context.Background(), 20*time.Millisecond)
	defer cancel()
	reqCanceled := httptest.NewRequest(http.MethodPost, "/api/slow", nil).WithContext(ctx)
	recCanceled := httptest.NewRecorder()
	if proxySrv.proxyToEngine(recCanceled, reqCanceled) {
		t.Fatal("proxyToEngine returned true on canceled request context")
	}
}

func TestLoginIPSeparatesVisitorsBehindTheTunnel(t *testing.T) {
	req := httptest.NewRequest(http.MethodPost, "/login", nil)
	req.RemoteAddr = "127.0.0.1:50000"
	req.Header.Set("CF-Connecting-IP", "198.51.100.7")
	if got := loginIP(req); got != "198.51.100.7" {
		t.Fatalf("tunnel visitor bucket = %q, want the Cloudflare client IP", got)
	}
	req.RemoteAddr = "10.0.0.5:50000" // a direct client cannot pick its bucket with the header
	if got := loginIP(req); got != "10.0.0.5" {
		t.Fatalf("direct client bucket = %q, want 10.0.0.5", got)
	}
}
