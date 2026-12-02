package dashboard

import (
	"bufio"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"os"
	"path/filepath"
	"sort"
	"strconv"
	"strings"
	"time"

	"piquant-live/internal/cluster"
	"piquant-live/internal/discovery"
	"piquant-live/internal/execution"
	"piquant-live/internal/experiment"
	"piquant-live/internal/macro"
	"piquant-live/internal/models"
	"piquant-live/internal/models/common"
	"piquant-live/internal/paper"
	"piquant-live/internal/quant/alpha"
	"piquant-live/internal/quant/orchestrator"
	"piquant-live/internal/secrets"
	"piquant-live/internal/tax"
	"piquant-live/internal/trend"
)

// routes registers every handler.
func (s *Server) routes() {
	s.mux.HandleFunc("/", s.handleIndex)
	s.mux.HandleFunc("/manifest.json", s.handleManifest)
	s.mux.HandleFunc("/icon.svg", s.handleIcon)
	s.mux.HandleFunc("/login", s.handleLogin)
	s.mux.HandleFunc("/logout", s.handleLogout)
	s.mux.HandleFunc("/api/status", s.handleStatus)
	s.mux.HandleFunc("/api/health", s.handleHealth)
	s.mux.HandleFunc("/api/events", s.handleEvents)
	s.mux.HandleFunc("/api/logs", s.handleLogs)
	s.mux.HandleFunc("/api/peers", s.handlePeers)
	s.mux.HandleFunc("/api/experiments", s.handleExperiments)
	s.mux.HandleFunc("/api/experiments/run", s.handleExperimentRun)
	s.mux.HandleFunc("/api/experiments/cancel", s.handleExperimentCancel)
	s.mux.HandleFunc("/api/searches", s.handleSearches)
	s.mux.HandleFunc("/api/searches/run", s.handleSearchRun)
	s.mux.HandleFunc("/api/searches/quantum", s.handleQuantumSearchRun)
	s.mux.HandleFunc("/api/market/risk", s.handleMarketRisk)
	s.mux.HandleFunc("/api/market/regime", s.handleMarketRegime)
	s.mux.HandleFunc("/api/models", s.handleModels)
	s.mux.HandleFunc("/api/datasets", s.handleDatasets)
	s.mux.HandleFunc("/api/datasets/generate", s.handleDatasetGenerate)
	s.mux.HandleFunc("/api/datasets/capture", s.handleDatasetCapture)
	s.mux.HandleFunc("/api/mode", s.handleMode)
	s.mux.HandleFunc("/api/worker/eval", s.handleWorkerEval)
	s.mux.HandleFunc("/api/cluster/topology", s.handleClusterTopology)
	s.mux.HandleFunc("/api/paper/dryrun", s.handlePaperDryRun)
	s.mux.HandleFunc("/api/paper/tearsheet", s.handlePaperTearSheet)
	s.mux.HandleFunc("/api/paper/trend-blend", s.handlePaperTrendBlend)
	s.mux.HandleFunc("/api/recorder", s.handleRecorder)
	s.mux.HandleFunc("/api/paper/alpha-decay", s.handlePaperAlphaDecay)
	s.mux.HandleFunc("/api/paper/shadow-queue", s.handlePaperShadowQueue)
	s.mux.HandleFunc("/api/paper/schwab-plan", s.handlePaperSchwabPlan)
	s.mux.HandleFunc("/api/paper/tick-sim", s.handlePaperTickSim)
	s.mux.HandleFunc("/api/paper/mft", s.handlePaperMFT)
	s.mux.HandleFunc("/api/debug", s.handlePaperMFT)
	s.mux.HandleFunc("/api/tax", s.handleTax)
	s.mux.HandleFunc("/api/tax/export.csv", s.handleTaxExportCSV)
	s.mux.HandleFunc("/api/news", s.handleNews)
	s.mux.HandleFunc("/api/news/sentiment", s.handleNewsSentiment)
	s.mux.HandleFunc("/api/news/ingest", s.handleNewsIngest)
	s.mux.HandleFunc("/tax", s.handleTaxPage)
}

// handleManifest serves the installable Progressive Web App (PWA) manifest.
func (s *Server) handleManifest(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Content-Type", "application/manifest+json; charset=utf-8")
	w.Header().Set("Cache-Control", "public, max-age=3600")
	w.WriteHeader(http.StatusOK)
	_, _ = io.WriteString(w, `{
  "name": "PiQuant Live",
  "short_name": "PiQuant",
  "description": "Institutional Quantitative Research & Microstructure Forecasting Platform",
  "display": "standalone",
  "background_color": "#090d14",
  "theme_color": "#00e5a3",
  "start_url": "/",
  "scope": "/",
  "icons": [
    {
      "src": "/icon.svg",
      "sizes": "any",
      "type": "image/svg+xml",
      "purpose": "any maskable"
    }
  ]
}
`)
}

// handleIcon serves the self-contained vector application icon for PWA installation and browser tabs.
func (s *Server) handleIcon(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Content-Type", "image/svg+xml; charset=utf-8")
	w.Header().Set("Cache-Control", "public, max-age=86400")
	w.WriteHeader(http.StatusOK)
	_, _ = io.WriteString(w, `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 128 128" width="128" height="128">
  <rect width="128" height="128" rx="28" fill="#090d14"/>
  <rect x="6" y="6" width="116" height="116" rx="22" fill="none" stroke="#1e2c3c" stroke-width="2"/>
  <path d="M24 88 L46 66 L64 78 L86 42 L104 52" fill="none" stroke="#00d2ff" stroke-width="6" stroke-linecap="round" stroke-linejoin="round"/>
  <path d="M24 40 H104 M44 40 V96 M84 40 V84 C84 92 92 96 100 92" fill="none" stroke="#00e5a3" stroke-width="8" stroke-linecap="round" stroke-linejoin="round"/>
  <circle cx="86" cy="42" r="6" fill="#00e5a3"/>
</svg>`)
}

// handleHealth is the unauthenticated-by-token liveness probe peers use. It
// reveals only that the process is up and which role it has: no host metrics,
// no experiment names, no dataset paths.
func (s *Server) handleHealth(w http.ResponseWriter, r *http.Request) {
	writeJSON(w, http.StatusOK, map[string]any{
		"ok":   true,
		"role": string(s.opts.Role),
		"app":  s.opts.App,
		"v":    Version,
	})
}

// handleStatus returns the full status document. A peer token or a browser
// session is required.
func (s *Server) handleStatus(w http.ResponseWriter, r *http.Request) {
	switch s.authenticate(r) {
	case authPeer, authSession:
	default:
		writeJSON(w, http.StatusUnauthorized, map[string]string{"error": "authentication required"})
		return
	}
	writeJSON(w, http.StatusOK, s.Status(r.Context()))
}

// handlePeers returns only the peer table, for the auto-refresh path.
func (s *Server) handlePeers(w http.ResponseWriter, r *http.Request) {
	if s.authenticate(r) == authNone {
		writeJSON(w, http.StatusUnauthorized, map[string]string{"error": "authentication required"})
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{"peers": s.peers(r.Context())})
}

// handleEvents streams status over Server-Sent Events so the page needs no
// polling loop and no extra dependency. The stream ends when the client leaves
// or after maxStream so a forgotten tab cannot hold a connection forever.
func (s *Server) handleEvents(w http.ResponseWriter, r *http.Request) {
	if s.authenticate(r) == authNone {
		writeJSON(w, http.StatusUnauthorized, map[string]string{"error": "authentication required"})
		return
	}
	flusher, ok := w.(http.Flusher)
	if !ok {
		writeJSON(w, http.StatusInternalServerError, map[string]string{"error": "streaming unsupported"})
		return
	}
	w.Header().Set("Content-Type", "text/event-stream")
	w.Header().Set("Cache-Control", "no-store")
	w.Header().Set("Connection", "keep-alive")
	w.Header().Set("X-Accel-Buffering", "no")

	const (
		interval  = 2 * time.Second
		maxStream = 30 * time.Minute
	)
	deadline := time.NewTimer(maxStream)
	defer deadline.Stop()
	tick := time.NewTicker(interval)
	defer tick.Stop()

	send := func() bool {
		body, err := json.Marshal(s.Status(r.Context()))
		if err != nil {
			return false
		}
		if _, err := fmt.Fprintf(w, "event: status\ndata: %s\n\n", body); err != nil {
			return false
		}
		flusher.Flush()
		return true
	}
	if !send() {
		return
	}
	for {
		select {
		case <-r.Context().Done():
			return
		case <-s.shutdownCh:
			return
		case <-deadline.C:
			return
		case <-tick.C:
			if !send() {
				return
			}
		}
	}
}

// LogLine is one line the log viewer returns.
type LogLine struct {
	N    int    `json:"n"`    // line number within the file
	Text string `json:"text"` // redacted
	// Level is parsed from the line when it has a recognisable marker.
	Level string `json:"level"`
}

// LogResponse is the log endpoint's payload.
type LogResponse struct {
	Files   []string  `json:"files"`
	File    string    `json:"file"`
	Lines   []LogLine `json:"lines"`
	Matched int       `json:"matched"`
	Scanned int       `json:"scanned"`
	Error   string    `json:"error,omitempty"`
}

const (
	maxLogTail     = 2000
	maxLogLineSize = 16 << 10
)

// handleLogs tails a configured log file, filtering by substring and level.
//
// The file list is fixed at startup (Options.LogFiles): a request cannot name an
// arbitrary path, so the endpoint cannot be turned into a file reader for the
// rest of the disk. Every line passes through the secret redactor before it is
// returned.
func (s *Server) handleLogs(w http.ResponseWriter, r *http.Request) {
	if s.authenticate(r) == authNone {
		writeJSON(w, http.StatusUnauthorized, map[string]string{"error": "authentication required"})
		return
	}
	q := r.URL.Query()
	tail := atoiDefault(q.Get("tail"), 200)
	if tail < 1 {
		tail = 1
	}
	if tail > maxLogTail {
		tail = maxLogTail
	}
	filter := strings.ToLower(q.Get("q"))
	level := strings.ToUpper(q.Get("level"))
	name := q.Get("file")

	resp := LogResponse{Files: s.logNames()}
	path, ok := s.logPath(name)
	if !ok {
		resp.Error = "unknown log file"
		writeJSON(w, http.StatusBadRequest, resp)
		return
	}
	resp.File = name
	lines, matched, scanned, err := s.tail(path, tail, filter, level)
	if err != nil {
		resp.Error = err.Error()
		writeJSON(w, http.StatusOK, resp)
		return
	}
	resp.Lines, resp.Matched, resp.Scanned = lines, matched, scanned
	writeJSON(w, http.StatusOK, resp)
}

// logNames returns the file names the viewer offers, skipping missing files.
func (s *Server) logNames() []string {
	out := make([]string, 0, len(s.opts.LogFiles))
	for _, p := range s.opts.LogFiles {
		if _, err := os.Stat(p); err == nil {
			out = append(out, filepath.Base(p))
		}
	}
	return out
}

// logPath resolves a requested name against the configured list. Comparison is
// on the base name, so "..", an absolute path or a symlink inside the name
// cannot escape the list.
func (s *Server) logPath(name string) (string, bool) {
	if name == "" {
		if len(s.opts.LogFiles) == 0 {
			return "", false
		}
		name = filepath.Base(s.opts.LogFiles[0])
	}
	for _, p := range s.opts.LogFiles {
		if filepath.Base(p) == name {
			return p, true
		}
	}
	return "", false
}

// tail reads the last n lines that match, scanning the file once. A log file on
// a Pi can be hundreds of megabytes, so the read is streamed and only the
// retained window is held in memory.
func (s *Server) tail(path string, n int, filter, level string) ([]LogLine, int, int, error) {
	f, err := os.Open(path)
	if err != nil {
		return nil, 0, 0, fmt.Errorf("cannot open the log: %w", err)
	}
	defer f.Close()

	ring := make([]LogLine, 0, n)
	matched, scanned := 0, 0
	sc := bufio.NewScanner(f)
	sc.Buffer(make([]byte, 0, 64<<10), maxLogLineSize)
	for sc.Scan() {
		scanned++
		text := s.redact(sc.Text())
		lvl := lineLevel(text)
		if filter != "" && !strings.Contains(strings.ToLower(text), filter) {
			continue
		}
		if level != "" && lvl != level {
			continue
		}
		matched++
		ring = append(ring, LogLine{N: scanned, Text: text, Level: lvl})
		if len(ring) > n {
			ring = ring[1:]
		}
	}
	if err := sc.Err(); err != nil {
		return nil, matched, scanned, fmt.Errorf("cannot read the log: %w", err)
	}
	return ring, matched, scanned, nil
}

// lineLevel extracts a severity from the common log shapes: "level=info",
// "[warn]", "WARN:", "2026-11-02 INFO started", "[ERROR]".
//
// ERROR is checked first so a line that both warns and errors is reported as an
// error, and the bare-word form only matches at the start of a token so the
// word "warn" inside a message cannot promote a line.
func lineLevel(text string) string {
	upper := strings.ToUpper(text)
	for _, lvl := range []string{"ERROR", "WARN", "INFO", "DEBUG"} {
		token := " " + lvl
		for _, form := range []string{
			"LEVEL=" + lvl,
			"[" + lvl + "]",
			token + ":",
			token + " ",
			"[" + lvl,
		} {
			if strings.Contains(upper, form) {
				return lvl
			}
		}
	}
	if strings.HasPrefix(upper, "WARN:") || strings.HasPrefix(upper, "ERROR:") {
		return strings.SplitN(upper, ":", 2)[0]
	}
	return ""
}

func atoiDefault(s string, def int) int {
	if s == "" {
		return def
	}
	v, err := strconv.Atoi(s)
	if err != nil {
		return def
	}
	return v
}

// handleLogin exchanges the dashboard token for a session cookie.
func (s *Server) handleLogin(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodPost {
		http.Error(w, "method not allowed", http.StatusMethodNotAllowed)
		return
	}
	// Bound the form: a login is a few dozen bytes, and the body limit keeps
	// a malformed request from buffering.
	r.Body = http.MaxBytesReader(w, r.Body, 4<<10)
	ip := clientIP(false, r)
	if !s.lim.allow(ip) {
		wait := s.lim.retryAfter(ip).Round(time.Second)
		w.Header().Set("Retry-After", strconv.Itoa(int(wait.Seconds())+1))
		http.Error(w, "too many attempts; try again in "+wait.String(), http.StatusTooManyRequests)
		return
	}
	presented := r.FormValue("token")
	if !secrets.Equal(s.opts.Token, presented) {
		s.lim.fail(ip)
		http.Redirect(w, r, "/?error=1", http.StatusSeeOther)
		return
	}
	s.lim.succeed(ip)
	id, err := s.sess.issue(s.opts.Now())
	if err != nil {
		http.Error(w, "cannot issue a session", http.StatusInternalServerError)
		return
	}
	http.SetCookie(w, &http.Cookie{
		Name:     sessionCookie,
		Value:    id,
		Path:     "/",
		HttpOnly: true,
		SameSite: http.SameSiteStrictMode,
		// A LAN deployment is http://; Secure is set only when the request
		// arrived over TLS so the cookie is not silently dropped.
		Secure: r.TLS != nil,
	})
	http.Redirect(w, r, "/", http.StatusSeeOther)
}

func (s *Server) handleLogout(w http.ResponseWriter, r *http.Request) {
	if c, err := r.Cookie(sessionCookie); err == nil {
		s.sess.drop(c.Value)
	}
	http.SetCookie(w, &http.Cookie{Name: sessionCookie, Value: "", Path: "/", MaxAge: -1, HttpOnly: true})
	http.Redirect(w, r, "/", http.StatusSeeOther)
}

// handleIndex renders the login form or the panel.
func (s *Server) handleIndex(w http.ResponseWriter, r *http.Request) {
	if r.URL.Path != "/" {
		http.NotFound(w, r)
		return
	}
	w.Header().Set("Content-Type", "text/html; charset=utf-8")
	w.Header().Set("Cache-Control", "no-store")
	if s.authenticate(r) == authNone {
		s.renderLogin(w, r)
		return
	}
	_, _ = io.WriteString(w, indexHTML)
}

// htmlEscape is the minimal escaper the two inline templates need. Templates
// are constants, so values are limited to the error flag.
func htmlEscape(s string) string {
	return strings.NewReplacer("&", "&amp;", "<", "&lt;", ">", "&gt;", `"`, "&quot;").Replace(s)
}

func (s *Server) renderLogin(w http.ResponseWriter, r *http.Request) {
	failed := r.URL.Query().Get("error") != ""
	note := ""
	if failed {
		note = `<p class="err">That token was not accepted.</p>`
	}
	_, _ = io.WriteString(w, strings.Replace(loginHTML, "{{NOTE}}", note, 1))
}

// localAddrsForDisplay is a small helper for the login page footer.
func localAddrsForDisplay() []string {
	addrs, err := net.InterfaceAddrs()
	if err != nil {
		return nil
	}
	var out []string
	for _, a := range addrs {
		ip, _, err := net.ParseCIDR(a.String())
		if err != nil || ip.To4() == nil || ip.IsLoopback() {
			continue
		}
		out = append(out, ip.String())
	}
	sort.Strings(out)
	return out
}

func (s *Server) handleExperiments(w http.ResponseWriter, r *http.Request) {
	if s.authenticate(r) == authNone {
		writeJSON(w, http.StatusUnauthorized, map[string]string{"error": "authentication required"})
		return
	}
	if s.opts.Manager != nil {
		writeJSON(w, http.StatusOK, map[string]any{"experiments": s.opts.Manager.ListExperiments()})
		return
	}
	if s.proxyToEngine(w, r) {
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{"experiments": []*experiment.Experiment{}})
}

type runExperimentReq struct {
	Name       string         `json:"name"`
	Model      string         `json:"model"`
	FeatureSet string         `json:"feature_set"`
	Dataset    string         `json:"dataset"`
	Horizon    string         `json:"horizon"`
	Symbol     string         `json:"symbol"`
	Params     map[string]any `json:"params"`
}

func isWithinDir(base, target string) bool {
	rel, err := filepath.Rel(base, target)
	if err != nil {
		return false
	}
	return rel != "." && rel != ".." && !strings.HasPrefix(rel, ".."+string(filepath.Separator))
}

func (s *Server) resolveDatasetPath(raw string) (string, error) {
	raw = strings.TrimSpace(raw)
	if raw == "" {
		return "", errors.New("dataset path is required")
	}
	dirs := s.opts.DataDirs
	if len(dirs) == 0 {
		dirs = []string{"data"}
	}
	var candidate string
	if filepath.IsAbs(raw) {
		candidate = filepath.Clean(raw)
	} else {
		candidate = filepath.Join(dirs[0], raw)
	}
	absTarget, err := filepath.Abs(candidate)
	if err != nil {
		return "", fmt.Errorf("invalid dataset path: %w", err)
	}
	for _, d := range dirs {
		if d == "" {
			continue
		}
		absBase, err := filepath.Abs(filepath.Clean(d))
		if err != nil {
			continue
		}
		if isWithinDir(absBase, absTarget) {
			if realTarget, err := filepath.EvalSymlinks(absTarget); err == nil {
				if realBase, err := filepath.EvalSymlinks(absBase); err == nil {
					if !isWithinDir(realBase, realTarget) {
						return "", errors.New("dataset path escapes data directory")
					}
				}
			}
			return absTarget, nil
		}
	}
	return "", errors.New("dataset path must be within configured data directories")
}

func (s *Server) handleExperimentRun(w http.ResponseWriter, r *http.Request) {
	if s.authenticate(r) == authNone {
		writeJSON(w, http.StatusUnauthorized, map[string]string{"error": "authentication required"})
		return
	}
	if r.Method != http.MethodPost {
		http.Error(w, "method not allowed", http.StatusMethodNotAllowed)
		return
	}

	if s.opts.Manager == nil {
		if s.proxyToEngine(w, r) {
			return
		}
		writeJSON(w, http.StatusServiceUnavailable, map[string]string{"error": "research engine peer unavailable"})
		return
	}

	r.Body = http.MaxBytesReader(w, r.Body, 64<<10)
	var req runExperimentReq
	if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
		writeJSON(w, http.StatusBadRequest, map[string]string{"error": "invalid json: " + err.Error()})
		return
	}

	h, err := common.ParseHorizon(req.Horizon)
	if err != nil {
		h = common.H30s
	}
	if req.Model == "" {
		req.Model = "mlofi_ridge"
	}
	if req.FeatureSet == "" {
		req.FeatureSet = "multi"
	}
	if req.Symbol == "" {
		req.Symbol = "BTCUSDT"
	}
	if strings.ContainsAny(req.Symbol, `/\`) || strings.Contains(req.Symbol, "..") {
		writeJSON(w, http.StatusBadRequest, map[string]string{"error": "invalid symbol name"})
		return
	}

	datasetPath, err := s.resolveDatasetPath(req.Dataset)
	if err != nil {
		writeJSON(w, http.StatusBadRequest, map[string]string{"error": err.Error()})
		return
	}

	feas := s.opts.Manager.ValidateFeasibility(datasetPath, h)
	if !feas.Feasible {
		writeJSON(w, http.StatusBadRequest, map[string]any{"error": "feasibility check failed", "details": feas.Errors})
		return
	}

	exp := &experiment.Experiment{
		ID:         fmt.Sprintf("exp-%d", time.Now().Unix()),
		Name:       req.Name,
		Model:      req.Model,
		FeatureSet: req.FeatureSet,
		Dataset:    datasetPath,
		Horizon:    h,
		Symbol:     req.Symbol,
		Params:     req.Params,
		Split:      experiment.DefaultSplit(h),
		WorkerNode: "pi5",
	}
	if exp.Name == "" {
		exp.Name = fmt.Sprintf("%s on %s (%s)", exp.Model, filepath.Base(datasetPath), h)
	}

	if err := s.opts.Manager.LaunchExperiment(exp); err != nil {
		writeJSON(w, http.StatusConflict, map[string]string{"error": err.Error()})
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{"ok": true, "id": exp.ID})
}

func (s *Server) handleExperimentCancel(w http.ResponseWriter, r *http.Request) {
	if s.authenticate(r) == authNone {
		writeJSON(w, http.StatusUnauthorized, map[string]string{"error": "authentication required"})
		return
	}
	if r.Method != http.MethodPost {
		writeJSON(w, http.StatusMethodNotAllowed, map[string]string{"error": "method not allowed"})
		return
	}
	if s.opts.Manager == nil {
		if s.proxyToEngine(w, r) {
			return
		}
		writeJSON(w, http.StatusServiceUnavailable, map[string]string{"error": "research engine peer unavailable"})
		return
	}
	if err := s.opts.Manager.CancelActive(); err != nil {
		writeJSON(w, http.StatusBadRequest, map[string]string{"error": err.Error()})
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{"ok": true})
}

func (s *Server) handleSearches(w http.ResponseWriter, r *http.Request) {
	if s.authenticate(r) == authNone {
		writeJSON(w, http.StatusUnauthorized, map[string]string{"error": "authentication required"})
		return
	}
	if s.opts.Manager != nil {
		writeJSON(w, http.StatusOK, map[string]any{"searches": s.opts.Manager.ListSearches()})
		return
	}
	if s.proxyToEngine(w, r) {
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{"searches": []*experiment.ParameterSearch{}})
}

type runSearchReq struct {
	Name        string    `json:"name"`
	Model       string    `json:"model"`
	Dataset     string    `json:"dataset"`
	Horizon     string    `json:"horizon"`
	Symbol      string    `json:"symbol"`
	FeatureSets []string  `json:"feature_sets"`
	Lambdas     []float64 `json:"lambdas"`
}

func (s *Server) handleSearchRun(w http.ResponseWriter, r *http.Request) {
	if s.authenticate(r) == authNone {
		writeJSON(w, http.StatusUnauthorized, map[string]string{"error": "authentication required"})
		return
	}
	if r.Method != http.MethodPost {
		http.Error(w, "method not allowed", http.StatusMethodNotAllowed)
		return
	}

	if s.opts.Manager == nil {
		if s.proxyToEngine(w, r) {
			return
		}
		writeJSON(w, http.StatusServiceUnavailable, map[string]string{"error": "research engine peer unavailable"})
		return
	}

	r.Body = http.MaxBytesReader(w, r.Body, 64<<10)
	var req runSearchReq
	if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
		writeJSON(w, http.StatusBadRequest, map[string]string{"error": "invalid json: " + err.Error()})
		return
	}

	h, err := common.ParseHorizon(req.Horizon)
	if err != nil {
		h = common.H30s
	}
	datasetPath, err := s.resolveDatasetPath(req.Dataset)
	if err != nil {
		writeJSON(w, http.StatusBadRequest, map[string]string{"error": err.Error()})
		return
	}

	ps := &experiment.ParameterSearch{
		ID:      fmt.Sprintf("search-%d", time.Now().Unix()),
		Name:    req.Name,
		Model:   req.Model,
		Dataset: datasetPath,
		Horizon: h,
		Symbol:  req.Symbol,
	}
	if ps.Name == "" {
		ps.Name = fmt.Sprintf("Grid Search on %s (%s)", filepath.Base(datasetPath), h)
	}
	if ps.Model == "" {
		ps.Model = "mlofi_ridge"
	}
	if ps.Symbol == "" {
		ps.Symbol = "BTCUSDT"
	}

	space := experiment.DefaultSearchSpace()
	if len(req.FeatureSets) > 0 {
		space.FeatureSets = req.FeatureSets
	}
	if len(req.Lambdas) > 0 {
		space.Lambdas = req.Lambdas
	}

	if err := s.opts.Manager.LaunchSearch(ps, space); err != nil {
		writeJSON(w, http.StatusConflict, map[string]string{"error": err.Error()})
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{"ok": true, "id": ps.ID})
}

func (s *Server) handleModels(w http.ResponseWriter, r *http.Request) {
	if s.authenticate(r) == authNone {
		writeJSON(w, http.StatusUnauthorized, map[string]string{"error": "authentication required"})
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{
		"models":       models.Registry(),
		"feature_sets": models.AvailableFeatureSets(),
		"features":     models.FeatureNames(),
	})
}

func (s *Server) handleDatasets(w http.ResponseWriter, r *http.Request) {
	if s.authenticate(r) == authNone {
		writeJSON(w, http.StatusUnauthorized, map[string]string{"error": "authentication required"})
		return
	}
	if s.opts.Manager != nil {
		writeJSON(w, http.StatusOK, map[string]any{"datasets": s.opts.Manager.ListDatasets()})
		return
	}
	if s.proxyToEngine(w, r) {
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{"datasets": []experiment.DatasetMeta{}})
}

type genDatasetReq struct {
	Instrument string  `json:"instrument"`
	Records    int     `json:"records"`
	StartPrice float64 `json:"start_price"`
}

func (s *Server) handleDatasetGenerate(w http.ResponseWriter, r *http.Request) {
	if s.authenticate(r) == authNone {
		writeJSON(w, http.StatusUnauthorized, map[string]string{"error": "authentication required"})
		return
	}
	if r.Method != http.MethodPost {
		http.Error(w, "method not allowed", http.StatusMethodNotAllowed)
		return
	}

	if s.opts.Manager == nil {
		if s.proxyToEngine(w, r) {
			return
		}
		writeJSON(w, http.StatusServiceUnavailable, map[string]string{"error": "research engine peer unavailable"})
		return
	}

	r.Body = http.MaxBytesReader(w, r.Body, 64<<10)
	var req genDatasetReq
	_ = json.NewDecoder(r.Body).Decode(&req)
	if req.Instrument == "" {
		req.Instrument = "BTCUSDT"
	}
	if req.Records <= 0 {
		req.Records = 3000
	}
	const maxDatasetRecords = 250000
	if req.Records > maxDatasetRecords {
		writeJSON(w, http.StatusBadRequest, map[string]string{"error": fmt.Sprintf("records exceeds maximum (%d)", maxDatasetRecords)})
		return
	}
	if req.StartPrice <= 0 {
		if strings.Contains(req.Instrument, "ETH") {
			req.StartPrice = 3400.0
		} else {
			req.StartPrice = 68000.0
		}
	}

	dataDir := "data"
	if len(s.opts.DataDirs) > 0 {
		dataDir = s.opts.DataDirs[0]
	}
	_ = os.MkdirAll(dataDir, 0o755)

	if strings.ContainsAny(req.Instrument, `/\`) || strings.Contains(req.Instrument, "..") {
		writeJSON(w, http.StatusBadRequest, map[string]string{"error": "invalid instrument name"})
		return
	}
	filename := fmt.Sprintf("%s_sample_%d.jsonl", strings.ToLower(req.Instrument), time.Now().Unix())
	targetPath := filepath.Join(dataDir, filename)

	tick := 0.1
	if strings.Contains(req.Instrument, "ETH") {
		tick = 0.01
	}

	if err := experiment.GenerateSynthetic(targetPath, experiment.SyntheticOptions{
		Venue:      "binance",
		Instrument: req.Instrument,
		Records:    req.Records,
		StartPrice: req.StartPrice,
		TickSize:   tick,
		Seed:       time.Now().UnixNano(),
	}); err != nil {
		writeJSON(w, http.StatusInternalServerError, map[string]string{"error": err.Error()})
		return
	}

	s.opts.Manager.LogActivity(fmt.Sprintf("Generated new dataset: %s (%d records).", filename, req.Records))
	writeJSON(w, http.StatusOK, map[string]any{"ok": true, "filename": filename, "path": targetPath})
}

type captureDatasetReq struct {
	Symbol      string `json:"symbol"`
	DurationSec int    `json:"duration_sec"`
	Ticks       int    `json:"ticks"`
}

func (s *Server) handleDatasetCapture(w http.ResponseWriter, r *http.Request) {
	if s.authenticate(r) == authNone {
		writeJSON(w, http.StatusUnauthorized, map[string]string{"error": "authentication required"})
		return
	}
	if r.Method != http.MethodPost {
		http.Error(w, "method not allowed", http.StatusMethodNotAllowed)
		return
	}

	if s.opts.Manager == nil {
		if s.proxyToEngine(w, r) {
			return
		}
		writeJSON(w, http.StatusServiceUnavailable, map[string]string{"error": "research engine peer unavailable"})
		return
	}

	r.Body = http.MaxBytesReader(w, r.Body, 64<<10)
	var req captureDatasetReq
	_ = json.NewDecoder(r.Body).Decode(&req)
	if req.Symbol == "" {
		req.Symbol = "BTCUSDT"
	}
	if strings.ContainsAny(req.Symbol, `/\`) || strings.Contains(req.Symbol, "..") {
		writeJSON(w, http.StatusBadRequest, map[string]string{"error": "invalid symbol name"})
		return
	}
	if req.Ticks <= 0 {
		req.Ticks = 600
	}
	const (
		maxCaptureTicks       = 50000
		maxCaptureDurationSec = 3600
	)
	if req.Ticks > maxCaptureTicks {
		writeJSON(w, http.StatusBadRequest, map[string]string{"error": fmt.Sprintf("ticks exceeds maximum (%d)", maxCaptureTicks)})
		return
	}
	if req.DurationSec < 0 || req.DurationSec > maxCaptureDurationSec {
		writeJSON(w, http.StatusBadRequest, map[string]string{"error": fmt.Sprintf("duration_sec must be between 0 and %d", maxCaptureDurationSec)})
		return
	}

	dataDir := "data"
	if len(s.opts.DataDirs) > 0 {
		dataDir = s.opts.DataDirs[0]
	}

	info, err := experiment.CapturePublicMarketStream(dataDir, req.Symbol, req.DurationSec, req.Ticks)
	if err != nil {
		writeJSON(w, http.StatusInternalServerError, map[string]string{"error": err.Error()})
		return
	}

	checksumShort := info.Checksum
	if len(checksumShort) > 12 {
		checksumShort = checksumShort[:12]
	}
	s.opts.Manager.LogActivity(fmt.Sprintf("Recorded public market stream: %s (%d ticks, sha256=%s...).", info.Name, info.Records, checksumShort))
	writeJSON(w, http.StatusOK, map[string]any{
		"ok":       true,
		"filename": info.Name,
		"path":     info.Path,
		"dataset":  info,
	})
}

func (s *Server) handleMode(w http.ResponseWriter, r *http.Request) {
	if s.authenticate(r) == authNone {
		writeJSON(w, http.StatusUnauthorized, map[string]string{"error": "authentication required"})
		return
	}
	if r.Method == http.MethodPost {
		r.Body = http.MaxBytesReader(w, r.Body, 64<<10)
		var req struct {
			Mode        string `json:"mode"`
			ClusterMode string `json:"cluster_mode"`
		}
		if err := json.NewDecoder(r.Body).Decode(&req); err == nil {
			if req.Mode != "" {
				s.SetMode(req.Mode)
			}
			if req.ClusterMode != "" {
				s.SetClusterMode(req.ClusterMode)
			}
		}
	}
	writeJSON(w, http.StatusOK, map[string]any{
		"mode":         s.Mode(),
		"cluster_mode": s.ClusterMode(),
	})
}

// proxyToEngine forwards a request from Pi 3B dashboard to the Pi 5 research engine.
func (s *Server) proxyToEngine(w http.ResponseWriter, r *http.Request) bool {
	if s.opts.Discover == nil {
		return false
	}
	var engineEndpoint string
	for _, p := range s.opts.Discover.Peers() {
		if p.Role == discovery.RoleEngine {
			engineEndpoint = p.Endpoint()
			break
		}
	}
	if engineEndpoint == "" {
		return false
	}

	targetURL := engineEndpoint + r.URL.Path
	if r.URL.RawQuery != "" {
		targetURL += "?" + r.URL.RawQuery
	}

	req, err := http.NewRequestWithContext(r.Context(), r.Method, targetURL, r.Body)
	if err != nil {
		return false
	}
	req.Header.Set("Content-Type", r.Header.Get("Content-Type"))
	if s.opts.PeerToken != "" {
		req.Header.Set("Authorization", "Bearer "+s.opts.PeerToken)
	}

	client := s.proxyClient
	if client == nil {
		client = http.DefaultClient
	}
	resp, err := client.Do(req)
	if err != nil {
		return false
	}
	defer resp.Body.Close()

	for k, vv := range resp.Header {
		for _, v := range vv {
			w.Header().Add(k, v)
		}
	}
	w.WriteHeader(resp.StatusCode)
	_, _ = io.Copy(w, resp.Body)
	return true
}

func (s *Server) handleQuantumSearchRun(w http.ResponseWriter, r *http.Request) {
	if s.authenticate(r) == authNone {
		writeJSON(w, http.StatusUnauthorized, map[string]string{"error": "authentication required"})
		return
	}
	if r.Method != http.MethodPost {
		http.Error(w, "method not allowed", http.StatusMethodNotAllowed)
		return
	}

	if s.opts.Manager == nil {
		if s.proxyToEngine(w, r) {
			return
		}
		writeJSON(w, http.StatusServiceUnavailable, map[string]string{"error": "research engine peer unavailable"})
		return
	}

	r.Body = http.MaxBytesReader(w, r.Body, 64<<10)
	var req runSearchReq
	if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
		writeJSON(w, http.StatusBadRequest, map[string]string{"error": "invalid json: " + err.Error()})
		return
	}

	h, err := common.ParseHorizon(req.Horizon)
	if err != nil {
		h = common.H30s
	}
	datasetPath, err := s.resolveDatasetPath(req.Dataset)
	if err != nil {
		writeJSON(w, http.StatusBadRequest, map[string]string{"error": err.Error()})
		return
	}

	ps := &experiment.ParameterSearch{
		ID:      fmt.Sprintf("qsearch-%d", time.Now().Unix()),
		Name:    req.Name,
		Model:   req.Model,
		Dataset: datasetPath,
		Horizon: h,
		Symbol:  req.Symbol,
	}
	if ps.Name == "" {
		ps.Name = fmt.Sprintf("Quantum Annealing Search on %s (%s)", filepath.Base(datasetPath), h)
	}
	if ps.Model == "" {
		ps.Model = "mlofi_ridge"
	}
	if ps.Symbol == "" {
		ps.Symbol = "BTCUSDT"
	}

	opts := experiment.DefaultQuantumSearchOptions()
	if err := s.opts.Manager.LaunchQuantumSearch(ps, opts); err != nil {
		writeJSON(w, http.StatusConflict, map[string]string{"error": err.Error()})
		return
	}

	writeJSON(w, http.StatusOK, map[string]any{"ok": true, "search_id": ps.ID})
}

func (s *Server) handleMarketRisk(w http.ResponseWriter, r *http.Request) {
	if s.authenticate(r) == authNone {
		writeJSON(w, http.StatusUnauthorized, map[string]string{"error": "authentication required"})
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{
		"btc_regime": map[string]any{
			"status":            "nominal",
			"drop_velocity_bps": 1.2,
			"liquidity_state":   "healthy",
			"cascade_risk":      "low",
		},
		"eth_regime": map[string]any{
			"status":            "nominal",
			"drop_velocity_bps": 1.8,
			"liquidity_state":   "healthy",
			"cascade_risk":      "low",
		},
		"stablecoins": map[string]any{
			"usdt_usd_basis_bps": 0.5,
			"usdc_usd_basis_bps": -0.2,
			"depeg_alert":        false,
			"reserve_stress":     "low",
		},
	})
}

// handleMarketRegime returns market facts and the 20% rule label with its measured record per coin (PREREG73/74).
func (s *Server) handleMarketRegime(w http.ResponseWriter, r *http.Request) {
	if s.authenticate(r) == authNone {
		writeJSON(w, http.StatusUnauthorized, map[string]string{"error": "authentication required"})
		return
	}
	path := filepath.Join(s.resolveTrendDir(), "trend_state.json")
	st, err := s.cachedTrendState(path)
	if err != nil {
		writeJSON(w, http.StatusInternalServerError, map[string]string{"error": err.Error()})
		return
	}
	if st == nil {
		writeJSON(w, http.StatusOK, map[string]any{"status": "uninitialized", "path": path})
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{
		"status": "ok", "last_date": st.LastDate, "note": trend.RegimeNote, "coins": trend.RegimeFacts(st)})
}

// handleWorkerEval accepts distributed work-stealing candidate evaluations from Pi 5
// when running in dual_pi mode and hardware headroom is within safe limits.
func (s *Server) handleWorkerEval(w http.ResponseWriter, r *http.Request) {
	if s.authenticate(r) == authNone {
		writeJSON(w, http.StatusUnauthorized, map[string]string{"error": "authentication required"})
		return
	}
	if r.Method != http.MethodPost {
		http.Error(w, "method not allowed", http.StatusMethodNotAllowed)
		return
	}

	s.mu.Lock()
	host := s.last.Host
	s.mu.Unlock()
	if host.MemTotal > 0 && host.MemAvailable < 150<<20 {
		writeJSON(w, http.StatusServiceUnavailable, map[string]string{"error": "worker memory headroom below 150 MiB"})
		return
	}

	r.Body = http.MaxBytesReader(w, r.Body, 1<<20)
	var req experiment.WorkerEvalRequest
	if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
		writeJSON(w, http.StatusBadRequest, map[string]string{"error": "invalid json: " + err.Error()})
		return
	}

	nodeName := "pi3b"
	if s.opts.Role == discovery.RoleEngine {
		nodeName = "pi5"
	}
	res := experiment.EvaluateWorkerTrial(req, nodeName)
	writeJSON(w, http.StatusOK, res)
}

// handleClusterTopology serves the dual-Pi cluster link, topology and asymmetric delegation state.
func (s *Server) handleClusterTopology(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodGet {
		http.Error(w, "method not allowed", http.StatusMethodNotAllowed)
		return
	}
	if s.authenticate(r) == authNone {
		writeJSON(w, http.StatusUnauthorized, map[string]string{"error": "authentication required"})
		return
	}
	var snap cluster.ClusterSnapshot
	if s.delegator != nil {
		s.delegator.Snapshot(&snap)
	}
	pi5Tasks, pi3bTasks := []string{}, []string{}
	if s.delegator != nil {
		pi5Tasks, pi3bTasks = s.delegator.TaskLists()
	}

	// rtt_micros 0 means "not measured"; host health is in the peer list, not here.
	writeJSON(w, http.StatusOK, map[string]any{
		"link_protocol":        "PQLK-Binary-64B",
		"rtt_micros":           snap.LinkRTTMicros,
		"pi5_tasks":            pi5Tasks,
		"pi3b_delegated_tasks": pi3bTasks,
		"delegation_mode":      snap.Mode,
		"pi5_node": map[string]any{
			"role":         "RoleEngine",
			"arch":         "arm64",
			"cpu":          "Cortex-A76 @ 2.4GHz",
			"ram":          "8GB",
			"active_tasks": len(pi5Tasks),
		},
		"pi3b_node": map[string]any{
			"role":         "RoleDashboard",
			"arch":         "armv7",
			"cpu":          "Cortex-A53 @ 1.2GHz",
			"ram":          "1GB",
			"active_tasks": len(pi3bTasks),
		},
	})
}

// resolveDryRunState returns the current DryRunState from the active engine, checkpoint file, or an empty one.
func (s *Server) resolveDryRunState() paper.DryRunState {
	if s.opts.DryRun != nil {
		if eng, ok := s.opts.DryRun.(*paper.DryRunEngine); ok {
			return eng.State()
		}
	}

	statePaths := []string{
		"data/paper/dryrun_state.json",
		"/var/lib/piquant/data/paper/dryrun_state.json",
	}
	for _, dp := range s.opts.DataDirs {
		statePaths = append(statePaths, filepath.Join(dp, "paper", "dryrun_state.json"))
	}
	for _, sp := range statePaths {
		fi, err := os.Stat(sp)
		if err != nil || fi.IsDir() || fi.Size() <= 0 {
			continue
		}
		s.dryRunMu.Lock()
		if s.dryRunCache.valid && s.dryRunCache.path == sp && s.dryRunCache.modTime.Equal(fi.ModTime()) && s.dryRunCache.size == fi.Size() {
			cached := s.dryRunCache.state
			s.dryRunMu.Unlock()
			return cached
		}
		s.dryRunMu.Unlock()

		if b, err := os.ReadFile(sp); err == nil && len(b) > 0 {
			var parsed paper.DryRunState
			if err := json.Unmarshal(b, &parsed); err == nil && parsed.InitialCapital > 0 {
				s.dryRunMu.Lock()
				s.dryRunCache = dryRunStateCache{
					path:    sp,
					modTime: fi.ModTime(),
					size:    fi.Size(),
					state:   parsed,
					valid:   true,
				}
				s.dryRunMu.Unlock()
				return parsed
			}
		}
	}

	s.dryRunMu.Lock()
	s.dryRunCache.valid = false
	s.dryRunMu.Unlock()

	return paper.DryRunState{DataSource: "fallback"}
}

// handlePaperTearSheet exposes the institutional risk-adjusted performance tear-sheet
// for the 14-day autonomous paper money dry run.
func (s *Server) handlePaperTearSheet(w http.ResponseWriter, r *http.Request) {
	if s.authenticate(r) == authNone {
		writeJSON(w, http.StatusUnauthorized, map[string]string{"error": "authentication required"})
		return
	}

	drState := s.resolveDryRunState()
	tearSheet := paper.ComputeDryRunTearSheet(drState)
	resp := map[string]any{"status": "active", "tearsheet": tearSheet}
	if eng, ok := s.opts.DryRun.(*paper.DryRunEngine); ok {
		_, _, _, _, _, _, lastNs := eng.StreamStats()
		resp["watchdog"] = s.watchdogReport(time.Now(), lastNs)
	}
	writeJSON(w, http.StatusOK, resp)
}

// watchdogReport judges the feed from the last event the engine received, plus this host's heat.
func (s *Server) watchdogReport(now time.Time, lastEventNs int64) paper.WatchdogReport {
	s.mu.Lock()
	host := s.last.Host
	s.mu.Unlock()
	tempC := 0.0
	if host.TempOK {
		tempC = float64(host.TempC)
	}
	throttled := host.Throttle.Throttled || host.Throttle.ActiveThrottled
	return paper.NewDryRunWatchdog().Check(now.UnixNano(), lastEventNs, 0, 0, tempC, throttled)
}

// dryRunProvider defines the methods needed to report 14-day dry run state.
type dryRunProvider interface {
	State() any
	RecentFills() any
}

// handlePaperDryRun reports the 14-day autonomous dry run status, portfolio metrics,
// and execution telemetry.
func (s *Server) handlePaperDryRun(w http.ResponseWriter, r *http.Request) {
	if s.authenticate(r) == authNone {
		writeJSON(w, http.StatusUnauthorized, map[string]string{"error": "authentication required"})
		return
	}

	drState := s.resolveDryRunState()
	tearSheet := paper.ComputeDryRunTearSheet(drState)

	// 1. If an active DryRun instance is registered directly on the server:
	if s.opts.DryRun != nil {
		if eng, ok := s.opts.DryRun.(*paper.DryRunEngine); ok {
			fills := eng.RecentFills()
			ds := "live"
			if drState.DataSource != "" {
				ds = drState.DataSource
			}
			tot, dep, tr, gaps, reconn, fallb, lastNs := eng.StreamStats()
			streamStats := map[string]any{
				"total_events":      tot,
				"depth_updates":     dep,
				"trades":            tr,
				"gaps":              gaps,
				"reconnects":        reconn,
				"fallbacks":         fallb,
				"last_timestamp_ns": lastNs,
			}
			resp := map[string]any{
				"status":       "active",
				"data_source":  ds,
				"feed_venue":   eng.FeedVenue(),
				"state":        drState,
				"recent_fills": fills,
				"stream_stats": streamStats,
				"tearsheet":    tearSheet,
				"watchdog":     s.watchdogReport(time.Now(), lastNs),
			}
			if tca := eng.TCAMarkout(); tca != nil {
				if snap := tca.Snapshot(); snap.TotalFillsAnalyzed > 0 {
					resp["tca_markout"] = snap
				}
			}
			writeJSON(w, http.StatusOK, resp)
			return
		}
	}

	// 2. Reuse the resolved dry-run state (from cached disk checkpoint, or empty).
	writeJSON(w, http.StatusOK, map[string]any{
		"status":    "active",
		"state":     drState,
		"tearsheet": tearSheet,
	})
}

// handlePaperMFT provides deep real-time debugging diagnostics for Medium-Frequency
// Trading (MFT), multi-horizon momentum, Kalman trend state, dynamic strategy weights, and trailing stop protection.
func (s *Server) handlePaperMFT(w http.ResponseWriter, r *http.Request) {
	if s.authenticate(r) == authNone {
		writeJSON(w, http.StatusUnauthorized, map[string]string{"error": "authentication required"})
		return
	}

	st := s.resolveDryRunState()
	var orchReport *orchestrator.OrchestratorReport
	if eng, ok := s.opts.DryRun.(*paper.DryRunEngine); ok && eng.QuantOrchestrator() != nil {
		rep := eng.QuantOrchestrator().Report(time.Now())
		orchReport = &rep
	} else if st.QuantOrchestrator != nil {
		orchReport = st.QuantOrchestrator
	}

	writeJSON(w, http.StatusOK, map[string]any{
		"status":          "ok",
		"timestamp":       time.Now().UTC(),
		"mft_diagnostics": st.MFTDiagnostics,
		"orchestrator":    orchReport,
		"positions":       st.Positions,
		"leverage":        st.Leverage,
		"scalping_state":  st.ScalpingState,
	})
}

func (s *Server) resolveTrendDir() string {
	if s.opts.TrendDir != "" {
		return s.opts.TrendDir
	}
	for _, dp := range s.opts.DataDirs {
		cand := filepath.Join(dp, "trend")
		if _, err := os.Stat(filepath.Join(cand, "trend_state.json")); err == nil {
			return cand
		}
	}
	if home, err := os.UserHomeDir(); err == nil {
		return filepath.Join(home, "piquant-data", "trend")
	}
	return "data/trend"
}

func (s *Server) resolveCarryDir() string {
	if s.opts.CarryDir != "" {
		return s.opts.CarryDir
	}
	if home, err := os.UserHomeDir(); err == nil {
		return filepath.Join(home, "piquant-collect", "carry")
	}
	return "data/carry"
}

// handleRecorder returns the tick recorder's own status files (ticks_status.json and status.json in the
// collect directory, the parent of the carry directory) with their age in seconds. Missing files are null.
func (s *Server) handleRecorder(w http.ResponseWriter, r *http.Request) {
	if s.authenticate(r) == authNone {
		writeJSON(w, http.StatusUnauthorized, map[string]string{"error": "authentication required"})
		return
	}
	dir := filepath.Dir(s.resolveCarryDir())
	out := map[string]any{"dir": dir}
	for key, name := range map[string]string{"ticks": "ticks_status.json", "collector": "status.json"} {
		path := filepath.Join(dir, name)
		b, err := os.ReadFile(path)
		if err != nil {
			out[key] = nil
			continue
		}
		var v map[string]any
		if json.Unmarshal(b, &v) != nil {
			out[key] = nil
			continue
		}
		if fi, err := os.Stat(path); err == nil {
			v["age_seconds"] = time.Since(fi.ModTime()).Seconds()
		}
		out[key] = v
	}
	writeJSON(w, http.StatusOK, out)
}

func (s *Server) resolveDTB3Path() string {
	if s.opts.DTB3Path != "" {
		return s.opts.DTB3Path
	}
	for _, dp := range s.opts.DataDirs {
		cand := filepath.Join(dp, "macro", "DTB3.csv")
		if _, err := os.Stat(cand); err == nil {
			return cand
		}
	}
	if home, err := os.UserHomeDir(); err == nil {
		return filepath.Join(home, "piquant-data", "macro", "DTB3.csv")
	}
	return ""
}

func (s *Server) resolveEquitiesDir() string {
	if s.opts.EquitiesDir != "" {
		return s.opts.EquitiesDir
	}
	for _, dp := range s.opts.DataDirs {
		cand := filepath.Join(dp, "equities")
		if info, err := os.Stat(cand); err == nil && info.IsDir() {
			return cand
		}
	}
	return trend.DefaultEquitiesDir()
}

func (s *Server) resolvePingPlan(r *http.Request) *execution.PingExecutionPlan {
	force := r.URL.Query().Get("probe") == "1"
	s.pingMu.Lock()
	defer s.pingMu.Unlock()
	if !force && s.cachedPingPlan != nil && time.Since(s.cachedPingAt) < 10*time.Minute {
		cp := *s.cachedPingPlan
		return &cp
	}
	if s.opts.DisableLivePing {
		p := execution.PlanForLatency(nil, time.Now().UTC())
		s.cachedPingPlan = &p
		s.cachedPingAt = time.Now()
		return &p
	}
	lats := execution.ProbeEndpoints(r.Context(), execution.DefaultEndpoints, 2, 1500*time.Millisecond)
	p := execution.PlanForLatency(lats, time.Now().UTC())
	s.cachedPingPlan = &p
	s.cachedPingAt = time.Now()
	cp := p
	return &cp
}

// handlePaperTrendBlend exposes the PREREG6/35/36 daily trend scorecard, S36_qd_carry_blend
// composite target weights (70% Safe-QD + idle DTB3 + 30% C1 Carry), and ping execution plan.
// Optional query parameter: include_macro=true to include q57_full_fund (loads 12 equity CSVs, ~3ms).
func (s *Server) handlePaperTrendBlend(w http.ResponseWriter, r *http.Request) {
	if s.authenticate(r) == authNone {
		writeJSON(w, http.StatusUnauthorized, map[string]string{"error": "authentication required"})
		return
	}
	tPath := filepath.Join(s.resolveTrendDir(), "trend_state.json")
	st, err := s.cachedTrendState(tPath)
	if err != nil {
		writeJSON(w, http.StatusInternalServerError, map[string]string{"error": err.Error()})
		return
	}
	if st == nil {
		writeJSON(w, http.StatusOK, map[string]any{
			"status":    "uninitialized",
			"path":      tPath,
			"ping_plan": s.resolvePingPlan(r),
		})
		return
	}

	cState, _ := s.cachedCarryState(filepath.Join(s.resolveCarryDir(), "carry_state.json"))
	dtb3Path := s.resolveDTB3Path()
	rates, _ := s.cachedDTB3Rates(dtb3Path)
	plan := s.resolvePingPlan(r)

	scorecard := st.Score(time.Now().UTC())
	blends := make([]trend.BlendSummary, 0, 2)
	if bs, ok := trend.ComputeS36Blend(st, cState, rates, "S36_safe_qd_spot_1x", "S36_qd_carry_blend_spot", plan); ok {
		blends = append(blends, bs)
	}
	if bf, ok := trend.ComputeS36Blend(st, cState, rates, "S36_safe_qd_fut_1x", "S36_qd_carry_blend_fut", plan); ok {
		blends = append(blends, bf)
	}
	q42Blends := trend.ComputeQ42Blends(st, cState, rates, plan)
	q44Blends := trend.ComputeQ44Blends(st, cState, rates, plan)
	q51Blends := trend.ComputeQ51Blends(st, cState, rates, plan)
	q56Blends := trend.ComputeQ56Blends(st, cState, rates, plan)
	q57Blends := trend.ComputeQ57Blends(st, cState, rates, plan)

	// Lazy-load macro HRP only when explicitly requested (avoids 3ms/5MB equity CSV load)
	includeMacro := strings.ToLower(strings.TrimSpace(r.URL.Query().Get("include_macro"))) == "true"
	var fullFund trend.FullFundSummary
	var hasFullFund bool
	if includeMacro {
		macroSum, hasMacro := s.cachedMacroHRP(s.resolveEquitiesDir(), dtb3Path, rates)
		if hasMacro {
			fullFund, hasFullFund = trend.ComputeQ57FullFundWithMacro(st, cState, rates, macroSum, plan)
		}
	}

	resp := map[string]any{
		"status":                   "ok",
		"last_date":                st.LastDate,
		"scorecard":                scorecard,
		"s36_qd_carry_blend":       blends,
		"q42_expected_dd_blends":   q42Blends,
		"q44_vol_harvester_blends": q44Blends,
		"q51_volparity_blends":     q51Blends,
		"q56_quantum_fast_blends":  q56Blends,
		"q57_hrp_hurst_blends":     q57Blends,
		"venue_leverage_profiles":  paper.SupportedVenueProfiles(),
		"ping_plan":                plan,
	}
	if hasFullFund {
		resp["q57_full_fund"] = fullFund
	}
	writeJSON(w, http.StatusOK, resp)
}

// handlePaperSchwabPlan returns a read-only Charles Schwab v1 ETF proxy preview (IBIT, ETHA, SGOV, or full multi-asset Q57 ETFs)
// aligned to the chosen composite blend (default: Q42_dualspeed_60_40_carry_spot).
func (s *Server) handlePaperSchwabPlan(w http.ResponseWriter, r *http.Request) {
	if s.authenticate(r) == authNone {
		writeJSON(w, http.StatusUnauthorized, map[string]string{"error": "authentication required"})
		return
	}
	tPath := filepath.Join(s.resolveTrendDir(), "trend_state.json")
	st, err := s.cachedTrendState(tPath)
	if err != nil {
		writeJSON(w, http.StatusInternalServerError, map[string]string{"error": err.Error()})
		return
	}
	if st == nil {
		st = trend.NewState("")
	}
	cState, _ := s.cachedCarryState(filepath.Join(s.resolveCarryDir(), "carry_state.json"))
	dtb3Path := s.resolveDTB3Path()
	rates, _ := s.cachedDTB3Rates(dtb3Path)

	selector := r.URL.Query().Get("portfolio")
	navUSD := 0.0
	if rawNav := strings.TrimSpace(r.URL.Query().Get("nav")); rawNav != "" {
		if parsed, perr := strconv.ParseFloat(rawNav, 64); perr == nil && parsed > 0 {
			navUSD = parsed
		}
	}
	creds := execution.LoadSchwabCredentials(s.opts.SchwabEnvPath)
	client := s.schwabHTTPClient
	if client == nil {
		client = sharedHTTPClient
	}
	selNorm := strings.ToLower(strings.TrimSpace(selector))
	if selNorm == "q57_full_fund" || selNorm == "q57_full" || selNorm == "q57_macro" {
		macroSum, hasMacro := s.cachedMacroHRP(s.resolveEquitiesDir(), dtb3Path, rates)
		var full trend.FullFundSummary
		var ok bool
		if hasMacro {
			full, ok = trend.ComputeQ57FullFundWithMacro(st, cState, rates, macroSum, nil)
		}
		if !ok {
			writeJSON(w, http.StatusBadRequest, map[string]string{"error": "q57_full_fund equities data unavailable"})
			return
		}
		specs := []execution.SchwabTargetSpec{
			{Symbol: "IBIT", Role: "BTC Spot Proxy (Q57 Crypto)", TargetPct: full.CryptoBTCPortPct},
			{Symbol: "ETHA", Role: "ETH Spot Proxy (Q57 Crypto)", TargetPct: full.CryptoETHPortPct},
		}
		for _, mt := range full.MacroTargets {
			if mt.TargetPct > 0 {
				specs = append(specs, execution.SchwabTargetSpec{
					Symbol:    mt.Symbol,
					Role:      mt.Role + " (Q57 Macro HRP)",
					TargetPct: mt.TargetPct,
				})
			}
		}
		specs = append(specs, execution.SchwabTargetSpec{
			Symbol:    "SGOV",
			Role:      "Idle Crypto + Macro T-Bills (0-3m)",
			TargetPct: full.IdleSGOVPct,
		})
		plan := execution.BuildSchwabMultiAssetPlan(
			r.Context(), client, creds,
			s.opts.SchwabTokenURL, s.opts.SchwabMarketDataBase, s.opts.SchwabTraderBase,
			full.Name, specs, full.CarrySleevePct, navUSD,
		)
		writeJSON(w, http.StatusOK, map[string]any{
			"status":        "ok",
			"q57_full_fund": full,
			"schwab":        plan,
		})
		return
	}

	blend, ok := trend.SelectBlend(st, cState, rates, selector, nil)
	if !ok {
		writeJSON(w, http.StatusBadRequest, map[string]string{"error": "unknown or unavailable portfolio selector"})
		return
	}
	plan := execution.BuildSchwabPlanFromTargets(
		r.Context(), client, creds,
		s.opts.SchwabTokenURL, s.opts.SchwabMarketDataBase, s.opts.SchwabTraderBase,
		blend.Name, blend.TargetBTCPortPct, blend.TargetETHPortPct, blend.IdleTrendCashPct, blend.CarrySleevePct, navUSD,
	)
	writeJSON(w, http.StatusOK, map[string]any{
		"status": "ok",
		"blend":  blend,
		"schwab": plan,
	})
}

// handlePaperAlphaDecay runs the causal MFT alpha-decay detector & Multiplicative-Weights
// self-improving sleeve allocator across live tracked ledgers (Safe-QD, R3 Fast-Exit, C1 Carry, DTB3).
func (s *Server) handlePaperAlphaDecay(w http.ResponseWriter, r *http.Request) {
	if s.authenticate(r) == authNone {
		writeJSON(w, http.StatusUnauthorized, map[string]string{"error": "authentication required"})
		return
	}
	st, err := s.cachedTrendState(filepath.Join(s.resolveTrendDir(), "trend_state.json"))
	if err != nil {
		writeJSON(w, http.StatusInternalServerError, map[string]string{"error": err.Error()})
		return
	}
	if st == nil {
		st = trend.NewState("")
	}
	cState, _ := s.cachedCarryState(filepath.Join(s.resolveCarryDir(), "carry_state.json"))
	rates, _ := s.cachedDTB3Rates(s.resolveDTB3Path())

	extractRets := func(name string) []float64 {
		l := st.Ledgers[name]
		if l == nil {
			return nil
		}
		out := make([]float64, len(l.Days))
		for i, d := range l.Days {
			out[i] = d.Ret
		}
		return out
	}
	qdRets := extractRets("Q42_safe_qd_spot_1x")
	r3Rets := extractRets("Q42_r3_fastexit_qd_spot_1x")
	n := len(qdRets)
	if len(r3Rets) < n {
		n = len(r3Rets)
	}

	carryMap := map[string]float64{}
	if cState != nil {
		for _, d := range cState.Days {
			carryMap[d.Date] = d.Ret
		}
	}
	latestRate := 0.0
	if l := st.Ledgers["Q42_safe_qd_spot_1x"]; l != nil && n > 0 {
		firstDate := l.Days[0].Date
		var latestRateDate string
		for d, rVal := range rates {
			if d <= firstDate && d > latestRateDate {
				latestRateDate = d
				latestRate = rVal
			}
		}
	}
	carryRets := make([]float64, n)
	dtb3Rets := make([]float64, n)
	if l := st.Ledgers["Q42_safe_qd_spot_1x"]; l != nil && n > 0 {
		for i := 0; i < n; i++ {
			date := l.Days[i].Date
			carryRets[i] = carryMap[date]
			if rv, ok := rates[date]; ok {
				latestRate = rv
			}
			dtb3Rets[i] = latestRate / 100.0 / 365.0
		}
	}

	alloc := alpha.RunSelfImprovingLoop(map[string][]float64{
		"qd":    qdRets[:n],
		"r3":    r3Rets[:n],
		"carry": carryRets,
		"dtb3":  dtb3Rets,
	}, 0.15, 0.25, 0.70)

	writeJSON(w, http.StatusOK, map[string]any{
		"status":              "ok",
		"last_date":           st.LastDate,
		"self_improving_loop": alloc,
	})
}

// resolveReportsDir returns the preferred path where simulation report JSONs are stored.
func (s *Server) resolveReportsDir() string {
	candidates := []string{
		"data/paper/reports",
		"/var/lib/piquant/data/paper/reports",
	}
	for _, dp := range s.opts.DataDirs {
		candidates = append(candidates, filepath.Join(dp, "paper", "reports"))
	}
	for _, c := range candidates {
		if fi, err := os.Stat(c); err == nil && fi.IsDir() {
			return c
		}
	}
	if len(s.opts.DataDirs) > 0 {
		return filepath.Join(s.opts.DataDirs[0], "paper", "reports")
	}
	return "data/paper/reports"
}

// handlePaperTickSim exposes the 2-year tick simulation report.
func (s *Server) handlePaperTickSim(w http.ResponseWriter, r *http.Request) {
	if s.authenticate(r) == authNone {
		writeJSON(w, http.StatusUnauthorized, map[string]string{"error": "authentication required"})
		return
	}

	reportCandidates := []string{
		filepath.Join(s.resolveReportsDir(), "tick_simulation_2yr.json"),
		"/home/everett/piquant-data/reports/tick_simulation_2yr.json",
		"/home/everett/piquant-live/data/reports/tick_simulation_2yr.json",
		filepath.Join("data", "reports", "tick_simulation_2yr.json"),
		filepath.Join("..", "..", "data", "reports", "tick_simulation_2yr.json"),
	}

	for _, jsonPath := range reportCandidates {
		if data, err := os.ReadFile(jsonPath); err == nil {
			var payload any
			if err := json.Unmarshal(data, &payload); err == nil {
				writeJSON(w, http.StatusOK, payload)
				return
			}
		}
	}

	writeJSON(w, http.StatusNotFound, map[string]string{"error": "no tick simulation report"})
}

// resolveJournalPath locates the trade journal file dryrun_journal.jsonl.
func (s *Server) resolveJournalPath() string {
	candidates := []string{
		"data/paper/dryrun_journal.jsonl",
		"/var/lib/piquant/data/paper/dryrun_journal.jsonl",
	}
	if home, err := os.UserHomeDir(); err == nil {
		candidates = append(candidates, filepath.Join(home, "piquant-data", "paper", "dryrun_journal.jsonl"))
	}
	for _, dp := range s.opts.DataDirs {
		candidates = append(candidates, filepath.Join(dp, "paper", "dryrun_journal.jsonl"))
	}
	for _, c := range candidates {
		if fi, err := os.Stat(c); err == nil && !fi.IsDir() {
			return c
		}
	}
	if len(s.opts.DataDirs) > 0 {
		return filepath.Join(s.opts.DataDirs[0], "paper", "dryrun_journal.jsonl")
	}
	return "data/paper/dryrun_journal.jsonl"
}

func parseTaxYear(r *http.Request) int {
	year := time.Now().Year()
	if yearStr := r.URL.Query().Get("year"); yearStr != "" {
		if y, err := strconv.Atoi(yearStr); err == nil {
			year = y
		}
	}
	return year
}

func (s *Server) cachedTaxSummary(year int, fedRate, stateRate float64) *tax.TaxSummary {
	jPath := s.resolveJournalPath()
	fi, statErr := os.Stat(jPath)
	if statErr == nil && !fi.IsDir() {
		key := taxCacheKey{
			path:      jPath,
			year:      year,
			fedRate:   fedRate,
			stateRate: stateRate,
		}
		s.taxMu.Lock()
		if s.taxCache != nil {
			if entry, ok := s.taxCache[key]; ok && entry.modTime.Equal(fi.ModTime()) && entry.size == fi.Size() {
				s.taxMu.Unlock()
				return entry.summary
			}
		}
		s.taxMu.Unlock()

		calc := tax.NewCalculator(fedRate, stateRate)
		if summary, err := calc.CalculateFromJournalFile(jPath, year); err == nil && summary != nil {
			s.taxMu.Lock()
			if s.taxCache == nil {
				s.taxCache = make(map[taxCacheKey]taxCacheEntry)
			}
			if len(s.taxCache) >= 32 {
				clear(s.taxCache)
			}
			s.taxCache[key] = taxCacheEntry{
				modTime: fi.ModTime(),
				size:    fi.Size(),
				summary: summary,
			}
			s.taxMu.Unlock()
			return summary
		}
	}
	return &tax.TaxSummary{
		TaxYear:          year,
		GeneratedAt:      time.Now().UTC(),
		FederalRatePct:   fedRate,
		StateRatePct:     stateRate,
		EffectiveRatePct: fedRate + stateRate,
	}
}

// handleTax returns the comprehensive IRS Form 8949 / Schedule D tax summary.
func (s *Server) handleTax(w http.ResponseWriter, r *http.Request) {
	if s.authenticate(r) == authNone {
		writeJSON(w, http.StatusUnauthorized, map[string]string{"error": "authentication required"})
		return
	}

	year := parseTaxYear(r)

	fedRate := 24.0
	if fStr := r.URL.Query().Get("fed"); fStr != "" {
		if f, err := strconv.ParseFloat(fStr, 64); err == nil && f > 0 {
			fedRate = f
		}
	}

	stateRate := 9.3
	if sStr := r.URL.Query().Get("state"); sStr != "" {
		if st, err := strconv.ParseFloat(sStr, 64); err == nil && st > 0 {
			stateRate = st
		}
	}

	summary := s.cachedTaxSummary(year, fedRate, stateRate)
	writeJSON(w, http.StatusOK, summary)
}

// handleTaxExportCSV streams a ready-to-import IRS Form 8949 CSV file.
func (s *Server) handleTaxExportCSV(w http.ResponseWriter, r *http.Request) {
	if s.authenticate(r) == authNone {
		writeJSON(w, http.StatusUnauthorized, map[string]string{"error": "authentication required"})
		return
	}

	year := parseTaxYear(r)
	summary := s.cachedTaxSummary(year, 24.0, 9.3)

	csvBytes, err := tax.ExportForm8949CSV(summary)
	if err != nil {
		http.Error(w, err.Error(), http.StatusInternalServerError)
		return
	}

	w.Header().Set("Content-Type", "text/csv; charset=utf-8")
	w.Header().Set("Content-Disposition", fmt.Sprintf("attachment; filename=\"IRS_Form_8949_%d.csv\"", summary.TaxYear))
	w.Write(csvBytes)
}

// handleTaxPage serves the standalone tax accounting web page.
func (s *Server) handleTaxPage(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Content-Type", "text/html; charset=utf-8")
	w.Header().Set("Cache-Control", "no-store")
	if s.authenticate(r) == authNone {
		s.renderLogin(w, r)
		return
	}
	_, _ = io.WriteString(w, taxPageHTML)
}

// resolveNewsPipeline returns the active news pipeline from DryRun engine or the server's singleton fallback.
func (s *Server) resolveNewsPipeline() *macro.NewsPipeline {
	if s.opts.DryRun != nil {
		if eng, ok := s.opts.DryRun.(*paper.DryRunEngine); ok && eng.NewsPipeline() != nil {
			return eng.NewsPipeline()
		}
	}
	s.newsOnce.Do(func() {
		if s.newsPipeline == nil {
			dataDir := "data"
			if len(s.opts.DataDirs) > 0 && s.opts.DataDirs[0] != "" {
				dataDir = s.opts.DataDirs[0]
			}
			s.newsPipeline = macro.NewNewsPipeline(dataDir, "")
		}
	})
	return s.newsPipeline
}

// handleNews returns recent ingested and classified news items.
func (s *Server) handleNews(w http.ResponseWriter, r *http.Request) {
	if s.authenticate(r) == authNone {
		writeJSON(w, http.StatusUnauthorized, map[string]string{"error": "authentication required"})
		return
	}
	limit := 20
	if lStr := r.URL.Query().Get("limit"); lStr != "" {
		if parsed, err := strconv.Atoi(lStr); err == nil && parsed > 0 {
			limit = parsed
		}
	}
	pipe := s.resolveNewsPipeline()
	items := pipe.GetRecentNews(limit)
	writeJSON(w, http.StatusOK, map[string]any{
		"total": len(items),
		"news":  items,
	})
}

// handleNewsSentiment returns the aggregated real-time sentiment, time-decay weights,
// and defense states (bid kills, ask kills, spread expansions).
func (s *Server) handleNewsSentiment(w http.ResponseWriter, r *http.Request) {
	if s.authenticate(r) == authNone {
		writeJSON(w, http.StatusUnauthorized, map[string]string{"error": "authentication required"})
		return
	}
	pipe := s.resolveNewsPipeline()
	report := pipe.Evaluate(time.Now())
	writeJSON(w, http.StatusOK, report)
}

// handleNewsIngest handles incoming webhooks or manual news injections.
func (s *Server) handleNewsIngest(w http.ResponseWriter, r *http.Request) {
	if s.authenticate(r) == authNone {
		writeJSON(w, http.StatusUnauthorized, map[string]string{"error": "authentication required"})
		return
	}
	if r.Method != http.MethodPost {
		writeJSON(w, http.StatusMethodNotAllowed, map[string]string{"error": "method not allowed"})
		return
	}
	r.Body = http.MaxBytesReader(w, r.Body, 64<<10)
	var req struct {
		Title     string `json:"title"`
		Summary   string `json:"summary"`
		Source    string `json:"source"`
		URL       string `json:"url"`
		Timestamp string `json:"timestamp"`
	}
	if err := json.NewDecoder(r.Body).Decode(&req); err != nil || strings.TrimSpace(req.Title) == "" {
		writeJSON(w, http.StatusBadRequest, map[string]string{"error": "invalid payload: title required"})
		return
	}
	t := time.Now().UTC()
	if req.Timestamp != "" {
		if parsed, err := time.Parse(time.RFC3339, req.Timestamp); err == nil {
			t = parsed
		}
	}
	pipe := s.resolveNewsPipeline()
	item := pipe.IngestRawHeadline(req.Title, req.Summary, req.Source, req.URL, t)
	rep := pipe.Evaluate(time.Now())
	writeJSON(w, http.StatusOK, map[string]any{
		"ok":     true,
		"item":   item,
		"report": rep,
	})
}
