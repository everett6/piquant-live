package alert

import (
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"net/smtp"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"
)

func TestLoadEnv(t *testing.T) {
	dir := t.TempDir()
	p := filepath.Join(dir, "alert.env")
	_ = os.WriteFile(p, []byte("# comment\nexport PIQUANT_SMTP_USER=a@example.com\nPIQUANT_SMTP_PASS=\"abcd efgh ijkl mnop\"\n"), 0o600)
	c, err := LoadEnv(p)
	if err != nil || !c.Configured() || c.Pass != "abcdefghijklmnop" || c.To != "a@example.com" ||
		c.Addr != "smtp.gmail.com:587" {
		t.Fatalf("%+v %v", c, err)
	}
	c, err = LoadEnv(filepath.Join(dir, "missing"))
	if err != nil || c.Configured() {
		t.Fatal("missing file must give an unconfigured config, no error")
	}
}

func TestSendCooldownAndMessage(t *testing.T) {
	var mu sync.Mutex
	var got []string
	done := make(chan struct{}, 4)
	now := time.Date(2026, 11, 12, 0, 0, 0, 0, time.UTC)
	a := &Alerter{Cfg: Config{User: "a@example.com", Pass: "x", To: "b@example.com", Addr: "smtp.example.com:587"},
		Source: "pi", Cooldown: time.Hour, Logf: func(string, ...any) {},
		now: func() time.Time { return now },
		send: func(addr string, _ smtp.Auth, from string, to []string, msg []byte) error {
			mu.Lock()
			got = append(got, string(msg))
			mu.Unlock()
			done <- struct{}{}
			return nil
		}}
	if !a.Send("kill", "Kill switch", "line1\nline2") {
		t.Fatal("first send suppressed")
	}
	<-done
	if a.Send("kill", "Kill switch", "again") {
		t.Fatal("cooldown ignored")
	}
	now = now.Add(61 * time.Minute)
	if !a.Send("kill", "Kill switch", "later") {
		t.Fatal("cooldown never expires")
	}
	<-done
	mu.Lock()
	defer mu.Unlock()
	if len(got) != 2 || !strings.Contains(got[0], "Subject: [PiQuant pi] Kill switch\r\n") ||
		!strings.Contains(got[0], "line1\r\nline2") {
		t.Fatalf("messages %q", got)
	}
}

func TestUnconfiguredLogsOnly(t *testing.T) {
	var logged []string
	a := &Alerter{Source: "desktop", Cooldown: time.Hour,
		Logf: func(f string, args ...any) { logged = append(logged, f) },
		send: func(string, smtp.Auth, string, []string, []byte) error { t.Fatal("sent without config"); return nil }}
	a.Send("x", "subject", "body")
	if len(logged) != 1 {
		t.Fatalf("logged %v", logged)
	}
	var nilA *Alerter
	if nilA.Send("x", "s", "b") {
		t.Fatal("nil alerter must be a no-op")
	}
	if maskEmail("someone@example.com") != "s***@example.com" {
		t.Fatal("mask")
	}
}

func TestLogfSerialization(t *testing.T) {
	// Test that Logf calls are serialized (no concurrent access issues)
	var mu sync.Mutex
	var logged []string
	a := &Alerter{Source: "test", Cooldown: time.Hour,
		Logf: func(f string, args ...any) {
			mu.Lock()
			logged = append(logged, fmt.Sprintf(f, args...))
			mu.Unlock()
		},
		send: func(string, smtp.Auth, string, []string, []byte) error { return nil }}

	var wg sync.WaitGroup
	for i := 0; i < 10; i++ {
		wg.Add(1)
		go func(id int) {
			defer wg.Done()
			a.Send(fmt.Sprintf("key-%d", id), "subject", "body")
		}(i)
	}
	wg.Wait()

	// All 10 sends should have been logged (no cooldown conflict since keys differ)
	mu.Lock()
	if len(logged) != 10 {
		t.Fatalf("expected 10 log entries, got %d: %v", len(logged), logged)
	}
	mu.Unlock()
}

func TestDefaultCooldown(t *testing.T) {
	// Test that Cooldown defaults to 1 hour when not explicitly set
	var logged []string
	a := &Alerter{Source: "test", // Cooldown not set (zero value)
		Logf: func(f string, args ...any) { logged = append(logged, fmt.Sprintf(f, args...)) },
		send: func(string, smtp.Auth, string, []string, []byte) error { return nil }}

	now := time.Date(2026, 11, 12, 0, 0, 0, 0, time.UTC)
	a.now = func() time.Time { return now }

	// First send should succeed
	if !a.Send("key1", "subject", "body") {
		t.Fatal("first send should succeed")
	}
	if len(logged) != 1 {
		t.Fatalf("expected 1 log entry, got %d", len(logged))
	}

	// Second send with same key within default cooldown (1 hour) should be suppressed
	if a.Send("key1", "subject", "body") {
		t.Fatal("second send should be suppressed by default cooldown")
	}
	if len(logged) != 1 {
		t.Fatalf("expected still 1 log entry, got %d", len(logged))
	}

	// Advance time past default cooldown
	now = now.Add(61 * time.Minute)
	a.now = func() time.Time { return now }
	if !a.Send("key1", "subject", "body") {
		t.Fatal("send should succeed after cooldown expires")
	}
	if len(logged) != 2 {
		t.Fatalf("expected 2 log entries after cooldown expiry, got %d", len(logged))
	}
}

func TestSendNowRequiresConfig(t *testing.T) {
	a := &Alerter{Source: "test"}
	err := a.SendNow("subject", "body")
	if err == nil || err.Error() != "email not configured" {
		t.Fatalf("expected 'email not configured' error, got %v", err)
	}
}

func TestSendLogsBodyWhenEmailOff(t *testing.T) {
	var lines []string
	a := &Alerter{Source: "raspberrypi", Logf: func(f string, args ...any) { lines = append(lines, fmt.Sprintf(f, args...)) },
		now: func() time.Time { return time.Date(2026, 12, 2, 12, 0, 0, 0, time.Local) }} // noon: outside the WiFi-off quiet window
	long := strings.Repeat("x", 400)
	if !a.Send("venue-kraken", "Tick recording problem", "kraken websocket\ndisconnected for 5+ minutes") {
		t.Fatal("first send suppressed")
	}
	a.Send("gap-BTC", "Tick recording problem", long)
	if len(lines) != 2 {
		t.Fatalf("want 2 log lines, got %v", lines)
	}
	if lines[0] != "[ALERT] [PiQuant raspberrypi] Tick recording problem: kraken websocket disconnected for 5+ minutes" {
		t.Fatalf("unexpected log line %q", lines[0])
	}
	if !strings.HasSuffix(lines[1], "...") || len(lines[1]) > 360 {
		t.Fatalf("long body not capped: %d chars", len(lines[1]))
	}
}

func TestWiFiOffWindowQuietsOnlyOutageAlerts(t *testing.T) {
	now := time.Date(2026, 12, 1, 23, 30, 0, 0, time.Local)
	a := &Alerter{Source: "pi", Logf: func(string, ...any) {}, now: func() time.Time { return now }}
	for _, k := range []string{"feed", "clock", "trend-guard-price", "venue-kraken", "stale-BTC-USD", "gap-ETH-USD"} {
		if a.Send(k, "s", "b") {
			t.Fatalf("%s sent during the nightly WiFi-off", k)
		}
	}
	if !a.Send("kill", "s", "b") || !a.Send("ticks-flush", "s", "b") {
		t.Fatal("kill or disk-write alert quieted")
	}
	now = time.Date(2026, 12, 2, 2, 10, 0, 0, time.Local)
	if a.Send("feed", "s", "b") {
		t.Fatal("feed sent at 02:10")
	}
	now = time.Date(2026, 12, 2, 2, 15, 0, 0, time.Local)
	if !a.Send("feed", "s", "b") {
		t.Fatal("an outage past 02:15 must still alert")
	}
	now = time.Date(2026, 12, 2, 23, 4, 0, 0, time.Local)
	if !a.Send("clock", "s", "b") {
		t.Fatal("clock quieted at 23:04")
	}
}

func TestLoadEnvOptionalSinks(t *testing.T) {
	dir := t.TempDir()
	p := filepath.Join(dir, "alert.env")
	content := strings.Join([]string{
		"ALERT_WEBHOOK_URL=https://hooks.example.com/alert",
		"TELEGRAM_BOT_TOKEN=\"123:abc\"",
		"TELEGRAM_CHAT_ID='9999'",
	}, "\n") + "\n"
	if err := os.WriteFile(p, []byte(content), 0o600); err != nil {
		t.Fatal(err)
	}
	c, err := LoadEnv(p)
	if err != nil {
		t.Fatal(err)
	}
	if !c.Configured() || c.smtpConfigured() || !c.webhookConfigured() || !c.telegramConfigured() {
		t.Fatalf("unexpected sink flags: %+v", c)
	}
	if c.WebhookURL != "https://hooks.example.com/alert" || c.TelegramBotToken != "123:abc" || c.TelegramChatID != "9999" {
		t.Fatalf("unexpected values: %+v", c)
	}
}

func TestWebhookSink(t *testing.T) {
	var got struct {
		Subject string `json:"subject"`
		Body    string `json:"body"`
		SentAt  string `json:"sent_at"`
	}
	var status = http.StatusNoContent
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodPost {
			t.Errorf("expected POST, got %s", r.Method)
		}
		if ct := r.Header.Get("Content-Type"); ct != "application/json" {
			t.Errorf("expected application/json, got %s", ct)
		}
		if err := json.NewDecoder(r.Body).Decode(&got); err != nil {
			t.Errorf("decode body: %v", err)
		}
		w.WriteHeader(status)
	}))
	defer srv.Close()

	at := time.Date(2026, 12, 2, 12, 0, 0, 0, time.UTC)
	a := &Alerter{
		Cfg:    Config{WebhookURL: srv.URL},
		Source: "pi",
		Logf:   func(string, ...any) {},
		now:    func() time.Time { return at },
	}
	if err := a.SendNow("Kill switch", "halted"); err != nil {
		t.Fatalf("expected 2xx success, got %v", err)
	}
	if got.Subject != "[PiQuant pi] Kill switch" || got.Body != "halted" || got.SentAt != at.Format(time.RFC3339) {
		t.Fatalf("unexpected payload: %+v", got)
	}

	status = http.StatusInternalServerError
	if err := a.SendNow("Kill switch", "halted"); err == nil || !strings.Contains(err.Error(), "HTTP 500") {
		t.Fatalf("expected HTTP 500 error, got %v", err)
	}
}

func TestTelegramSink(t *testing.T) {
	var gotPath string
	var got struct {
		ChatID string `json:"chat_id"`
		Text   string `json:"text"`
	}
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		gotPath = r.URL.Path
		if r.Method != http.MethodPost {
			t.Errorf("expected POST, got %s", r.Method)
		}
		if err := json.NewDecoder(r.Body).Decode(&got); err != nil {
			t.Errorf("decode body: %v", err)
		}
		w.WriteHeader(http.StatusOK)
	}))
	defer srv.Close()

	a := &Alerter{
		Cfg:             Config{TelegramBotToken: "tok123", TelegramChatID: "42"},
		Source:          "desktop",
		Logf:            func(string, ...any) {},
		telegramBaseURL: srv.URL,
	}
	if err := a.SendNow("Feed down", "timeout"); err != nil {
		t.Fatalf("unexpected error: %v", err)
	}
	if gotPath != "/bottok123/sendMessage" {
		t.Fatalf("unexpected path: %s", gotPath)
	}
	if got.ChatID != "42" || got.Text != "[PiQuant desktop] Feed down\n\ntimeout" {
		t.Fatalf("unexpected payload: %+v", got)
	}
}

func TestPartialSinkFailureDoesNotReturnError(t *testing.T) {
	failSrv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.WriteHeader(http.StatusBadGateway)
	}))
	defer failSrv.Close()
	okSrv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.WriteHeader(http.StatusOK)
	}))
	defer okSrv.Close()

	var logs []string
	a := &Alerter{
		Cfg: Config{
			WebhookURL:       failSrv.URL,
			TelegramBotToken: "t",
			TelegramChatID:   "c",
		},
		Source:          "pi",
		telegramBaseURL: okSrv.URL,
		Logf:            func(f string, args ...any) { logs = append(logs, fmt.Sprintf(f, args...)) },
	}
	if err := a.SendNow("Test", "body"); err != nil {
		t.Fatalf("expected nil when one sink succeeds, got %v", err)
	}
	if len(logs) != 1 || !strings.Contains(logs[0], "webhook failed") {
		t.Fatalf("expected failed sink log, got %v", logs)
	}
}

func TestWaitCoversAlertsStillBeingDelivered(t *testing.T) {
	var got atomic.Int32
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		time.Sleep(50 * time.Millisecond)
		got.Add(1)
	}))
	defer srv.Close()
	a := &Alerter{Cfg: Config{WebhookURL: srv.URL}, Cooldown: time.Hour}
	a.Send("k", "s", "b")
	a.Wait()
	if got.Load() != 1 {
		t.Fatal("Wait returned before the alert was delivered")
	}
}
