// Package alert sends owner alerts by email (Gmail SMTP with an app password). Credentials live in an env file on
// the machine, never in git:
//
//	PIQUANT_SMTP_USER=you@gmail.com
//	PIQUANT_SMTP_PASS=<16-character Gmail app password>
//	PIQUANT_ALERT_TO=you@gmail.com        (optional; defaults to PIQUANT_SMTP_USER)
//	PIQUANT_SMTP_ADDR=smtp.gmail.com:587  (optional)
//	ALERT_WEBHOOK_URL=https://...         (optional; JSON POST sink)
//	TELEGRAM_BOT_TOKEN=...                (optional; Telegram Bot API sink)
//	TELEGRAM_CHAT_ID=...                  (optional; required with TELEGRAM_BOT_TOKEN)
//
// Without the file every alert is still printed to the log, so nothing is lost before the owner sets it up.
package alert

import (
	"bufio"
	"bytes"
	"crypto/tls"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log"
	"net"
	"net/http"
	"net/smtp"
	"net/url"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"time"
)

// DefaultEnvPath is ~/.config/piquant/alert.env.
func DefaultEnvPath() string {
	home, _ := os.UserHomeDir()
	return filepath.Join(home, ".config", "piquant", "alert.env")
}

// Config is the alert sink setup (SMTP, optional Webhook, optional Telegram).
type Config struct {
	User, Pass, To, Addr string
	WebhookURL           string
	TelegramBotToken     string
	TelegramChatID       string
}

func (c Config) smtpConfigured() bool     { return c.User != "" && c.Pass != "" }
func (c Config) webhookConfigured() bool  { return c.WebhookURL != "" }
func (c Config) telegramConfigured() bool { return c.TelegramBotToken != "" && c.TelegramChatID != "" }

// Configured reports whether any alert sink can be sent.
func (c Config) Configured() bool {
	return c.smtpConfigured() || c.webhookConfigured() || c.telegramConfigured()
}

// LoadEnv reads KEY=VALUE lines (# comments and blank lines ignored; quotes stripped). A missing file gives an
// empty config and no error.
func LoadEnv(path string) (Config, error) {
	c := Config{Addr: "smtp.gmail.com:587"}
	f, err := os.Open(path)
	if os.IsNotExist(err) {
		return c, nil
	}
	if err != nil {
		return c, err
	}
	defer f.Close()
	sc := bufio.NewScanner(f)
	for sc.Scan() {
		line := strings.TrimSpace(sc.Text())
		if line == "" || strings.HasPrefix(line, "#") {
			continue
		}
		k, v, ok := strings.Cut(line, "=")
		if !ok {
			continue
		}
		v = strings.Trim(strings.TrimSpace(v), `"'`)
		switch strings.TrimSpace(strings.TrimPrefix(k, "export ")) {
		case "PIQUANT_SMTP_USER":
			c.User = v
		case "PIQUANT_SMTP_PASS":
			c.Pass = strings.ReplaceAll(v, " ", "") // Google shows app passwords in groups of four
		case "PIQUANT_ALERT_TO":
			c.To = v
		case "PIQUANT_SMTP_ADDR":
			c.Addr = v
		case "ALERT_WEBHOOK_URL":
			c.WebhookURL = v
		case "TELEGRAM_BOT_TOKEN":
			c.TelegramBotToken = v
		case "TELEGRAM_CHAT_ID":
			c.TelegramChatID = v
		}
	}
	if c.To == "" {
		c.To = c.User
	}
	return c, sc.Err()
}

// Alerter sends alerts, at most one per key per Cooldown.
type Alerter struct {
	Cfg      Config
	Source   string // e.g. "pi" or "desktop", shown in the subject
	Cooldown time.Duration
	Logf     func(format string, a ...any)

	send            func(addr string, a smtp.Auth, from string, to []string, msg []byte) error
	telegramBaseURL string // optional override for tests; defaults to https://api.telegram.org
	now             func() time.Time
	mu              sync.Mutex // protects last map and logf serialization
	last            map[string]time.Time
	sending         sync.WaitGroup // deliveries in flight, see Wait
}

// New loads the env file and returns an alerter (sinks off when the file is missing).
func New(envPath, source string) *Alerter {
	cfg, err := LoadEnv(envPath)
	a := &Alerter{Cfg: cfg, Source: source, Cooldown: time.Hour}
	if err != nil {
		a.logf("[ALERT] cannot read %s: %v (email off)", envPath, err)
	}
	if cfg.smtpConfigured() {
		a.logf("[ALERT] email alerts on (to %s)", maskEmail(cfg.To))
	}
	if cfg.webhookConfigured() {
		a.logf("[ALERT] webhook alerts on")
	}
	if cfg.telegramConfigured() {
		a.logf("[ALERT] telegram alerts on")
	}
	if !cfg.Configured() {
		a.logf("[ALERT] email not configured (%s missing or incomplete); alerts go to the log only", envPath)
	}
	return a
}

func (a *Alerter) logf(format string, args ...any) {
	a.mu.Lock()
	defer a.mu.Unlock()
	if a.Logf != nil {
		a.Logf(format, args...)
		return
	}
	log.Printf(format, args...) // timestamped: the Pi engine log has no other time on these lines
}

func (a *Alerter) clock() time.Time {
	if a.now != nil {
		return a.now()
	}
	return time.Now()
}

// Send emails subject/body unless the same key was sent within Cooldown. It never blocks the caller for long:
// mail goes out on a goroutine. Returns false when suppressed by the cooldown. Safe on a nil Alerter.
func (a *Alerter) Send(key, subject, body string) bool {
	if a == nil {
		return false
	}
	now := a.clock()
	if wifiOffKey(key) && inWiFiOff(now) {
		return false // not stamped: an outage that outlasts the window still alerts right after it
	}
	cooldown := a.Cooldown
	if cooldown <= 0 {
		cooldown = time.Hour // default non-zero cooldown
	}
	a.mu.Lock()
	if a.last == nil {
		a.last = map[string]time.Time{}
	}
	if t, ok := a.last[key]; ok && now.Sub(t) < cooldown {
		a.mu.Unlock()
		return false
	}
	a.last[key] = now
	a.mu.Unlock()
	subj := fmt.Sprintf("[PiQuant %s] %s", a.Source, subject)
	a.logf("[ALERT] %s: %s", subj, logLine(body))
	if !a.Cfg.Configured() {
		return true
	}
	a.sending.Add(1)
	go func() {
		defer a.sending.Done()
		if err := a.deliver(subj, body, now); err != nil {
			a.logf("[ALERT] delivery failed: %v", err)
			a.mu.Lock()
			if a.last[key].Equal(now) {
				delete(a.last, key)
			}
			a.mu.Unlock()
		}
	}()
	return true
}

// The home WiFi is switched off every night, about 23:10-02:03 local time (owner, 2026-12-01). These alerts only say
// the internet is gone, so they stay quiet from 23:05 to 02:15; every other alert is sent as usual.
var wifiOffKeys = map[string]bool{"feed": true, "clock": true, "trend-guard-price": true}

// wifiOffKey also covers the recorder's per-venue and per-coin keys (venue-kraken, stale-BTC-USD, gap-ETH-USD).
func wifiOffKey(key string) bool {
	return wifiOffKeys[key] || strings.HasPrefix(key, "venue-") || strings.HasPrefix(key, "stale-") ||
		strings.HasPrefix(key, "gap-")
}

func inWiFiOff(t time.Time) bool {
	t = t.Local()
	m := t.Hour()*60 + t.Minute()
	return m >= 23*60+5 || m < 2*60+15
}

// logLine flattens an alert body to one log line (capped at 300 chars) so the log alone says what went wrong
// when email is off.
func logLine(body string) string {
	b := strings.Join(strings.Fields(body), " ")
	if len(b) > 300 {
		b = b[:297] + "..."
	}
	return b
}

// Wait blocks until every alert handed to Send is delivered or has failed. Call it before a short command exits.
func (a *Alerter) Wait() { a.sending.Wait() }

// SendNow is Send but synchronous, returning the delivery error (for `piquant alert-test`).
func (a *Alerter) SendNow(subject, body string) error {
	subj := fmt.Sprintf("[PiQuant %s] %s", a.Source, subject)
	if !a.Cfg.Configured() {
		return fmt.Errorf("email not configured")
	}
	return a.deliver(subj, body, a.clock())
}

func (a *Alerter) deliver(subject, body string, at time.Time) error {
	var errs []error
	succeeded := 0
	if a.Cfg.smtpConfigured() {
		if err := a.deliverSMTP(subject, body, at); err != nil {
			a.logf("[ALERT] email failed: %v", err)
			errs = append(errs, fmt.Errorf("email: %w", err))
		} else {
			succeeded++
		}
	}
	if a.Cfg.webhookConfigured() {
		if err := a.deliverWebhook(subject, body, at); err != nil {
			a.logf("[ALERT] webhook failed: %v", err)
			errs = append(errs, fmt.Errorf("webhook: %w", err))
		} else {
			succeeded++
		}
	}
	if a.Cfg.telegramConfigured() {
		if err := a.deliverTelegram(subject, body); err != nil {
			a.logf("[ALERT] telegram failed: %v", err)
			errs = append(errs, fmt.Errorf("telegram: %w", err))
		} else {
			succeeded++
		}
	}
	if succeeded == 0 && len(errs) > 0 {
		return errors.Join(errs...)
	}
	return nil
}

func (a *Alerter) deliverSMTP(subject, body string, at time.Time) error {
	host := a.Cfg.Addr
	if i := strings.LastIndex(host, ":"); i >= 0 {
		host = host[:i]
	}
	var rcpts []string
	for _, r := range strings.Split(a.Cfg.To, ",") {
		if r = strings.TrimSpace(r); r != "" {
			rcpts = append(rcpts, r)
		}
	}
	msg := buildMessage(a.Cfg.User, strings.Join(rcpts, ", "), subject, body, at)
	send := a.send
	if send == nil {
		send = sendMailWithTimeout // bounded dial/read/write deadlines so WiFi drops never hang
	}
	return send(a.Cfg.Addr, smtp.PlainAuth("", a.Cfg.User, a.Cfg.Pass, host), a.Cfg.User, rcpts, msg)
}

func (a *Alerter) deliverWebhook(subject, body string, at time.Time) error {
	payload := struct {
		Subject string `json:"subject"`
		Body    string `json:"body"`
		SentAt  string `json:"sent_at"`
	}{
		Subject: subject,
		Body:    body,
		SentAt:  at.UTC().Format(time.RFC3339),
	}
	return postJSON(a.Cfg.WebhookURL, payload)
}

func (a *Alerter) deliverTelegram(subject, body string) error {
	base := a.telegramBaseURL
	if base == "" {
		base = "https://api.telegram.org"
	}
	url := fmt.Sprintf("%s/bot%s/sendMessage", strings.TrimRight(base, "/"), a.Cfg.TelegramBotToken)
	payload := struct {
		ChatID string `json:"chat_id"`
		Text   string `json:"text"`
	}{
		ChatID: a.Cfg.TelegramChatID,
		Text:   subject + "\n\n" + body,
	}
	return postJSON(url, payload)
}

func postJSON(targetURL string, payload any) error {
	data, err := json.Marshal(payload)
	if err != nil {
		return err
	}
	client := &http.Client{Timeout: 5 * time.Second}
	resp, err := client.Post(targetURL, "application/json", bytes.NewReader(data))
	if err != nil {
		// Unwrap *url.Error so Telegram bot tokens and webhook secret paths/queries never leak into logs.
		var ue *url.Error
		if errors.As(err, &ue) && ue.Err != nil {
			return fmt.Errorf("request failed: %w", ue.Err)
		}
		return errors.New("request failed")
	}
	defer resp.Body.Close()
	_, _ = io.Copy(io.Discard, resp.Body)
	if resp.StatusCode < 200 || resp.StatusCode >= 300 {
		return fmt.Errorf("HTTP %d", resp.StatusCode)
	}
	return nil
}

func sendMailWithTimeout(addr string, auth smtp.Auth, from string, to []string, msg []byte) error {
	conn, err := net.DialTimeout("tcp", addr, 15*time.Second)
	if err != nil {
		return err
	}
	_ = conn.SetDeadline(time.Now().Add(30 * time.Second))
	host := addr
	if h, _, err := net.SplitHostPort(addr); err == nil {
		host = h
	}
	c, err := smtp.NewClient(conn, host)
	if err != nil {
		_ = conn.Close()
		return err
	}
	defer c.Close()
	if ok, _ := c.Extension("STARTTLS"); ok {
		if err := c.StartTLS(&tls.Config{ServerName: host}); err != nil {
			return err
		}
	}
	if auth != nil {
		if err := c.Auth(auth); err != nil {
			return err
		}
	}
	if err := c.Mail(from); err != nil {
		return err
	}
	for _, addr := range to {
		if err := c.Rcpt(addr); err != nil {
			return err
		}
	}
	w, err := c.Data()
	if err != nil {
		return err
	}
	if _, err := w.Write(msg); err != nil {
		_ = w.Close()
		return err
	}
	if err := w.Close(); err != nil {
		return err
	}
	return c.Quit()
}

func buildMessage(from, to, subject, body string, at time.Time) []byte {
	clean := func(s string) string { return strings.NewReplacer("\r", " ", "\n", " ").Replace(s) }
	var b strings.Builder
	fmt.Fprintf(&b, "From: %s\r\nTo: %s\r\nSubject: %s\r\nDate: %s\r\n", clean(from), clean(to), clean(subject),
		at.UTC().Format(time.RFC1123Z))
	b.WriteString("MIME-Version: 1.0\r\nContent-Type: text/plain; charset=utf-8\r\n\r\n")
	b.WriteString(strings.ReplaceAll(body, "\n", "\r\n"))
	b.WriteString("\r\n")
	return []byte(b.String())
}

func maskEmail(s string) string {
	at := strings.Index(s, "@")
	if at <= 1 {
		return "***"
	}
	return s[:1] + "***" + s[at:]
}
