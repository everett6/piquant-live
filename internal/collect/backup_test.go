package collect

import (
	"bytes"
	"compress/gzip"
	"context"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

func TestBackupFetchDueAndPrune(t *testing.T) {
	dest := t.TempDir()
	src := t.TempDir()
	if err := os.MkdirAll(filepath.Join(src, "paper"), 0o755); err != nil {
		t.Fatal(err)
	}
	_ = os.WriteFile(filepath.Join(src, "paper", "dryrun_state.json"), []byte(`{"equity":200}`), 0o644)
	var logs []string
	b := &backupRunner{
		cfg: BackupConfig{Dest: dest, Keep: 2, Hour: 3, command: func(ctx context.Context) *exec.Cmd {
			return exec.CommandContext(ctx, "tar", "czf", "-", "-C", src, "paper")
		}},
		logf: func(f string, a ...any) { logs = append(logs, f) },
	}
	for _, d := range []string{"2026-11-01", "2026-11-02", "2026-11-03"} {
		_ = os.WriteFile(filepath.Join(dest, d+".tar.gz"), []byte{0x1f, 0x8b}, 0o644)
	}
	early := time.Date(2026, 11, 11, 2, 0, 0, 0, time.Local)
	if b.due(early) {
		t.Fatal("due before the backup hour")
	}
	now := time.Date(2026, 11, 11, 4, 0, 0, 0, time.Local)
	b.tick(context.Background(), now)
	got, _ := filepath.Glob(filepath.Join(dest, "*.tar.gz"))
	if len(got) != 2 || !strings.HasSuffix(got[1], "2026-11-11.tar.gz") {
		t.Fatalf("archives = %v, logs %v", got, logs)
	}
	out, err := exec.Command("tar", "tzf", got[1]).Output()
	if err != nil || !strings.Contains(string(out), "paper/dryrun_state.json") {
		t.Fatalf("archive contents %q, %v", out, err)
	}
	if b.due(now.Add(time.Hour)) {
		t.Fatal("due again after today's archive exists")
	}
}

func TestBackupFailureLeavesNoArchiveAndWaits(t *testing.T) {
	dest := t.TempDir()
	var logs []string
	b := &backupRunner{
		cfg: BackupConfig{Dest: dest, Keep: 30, command: func(ctx context.Context) *exec.Cmd {
			return exec.CommandContext(ctx, "sh", "-c", "echo boom >&2; exit 3")
		}},
		logf: func(f string, a ...any) { logs = append(logs, f) },
	}
	now := time.Date(2026, 11, 11, 4, 0, 0, 0, time.Local)
	b.tick(context.Background(), now)
	if m, _ := filepath.Glob(filepath.Join(dest, "*")); len(m) != 0 {
		t.Fatalf("left files %v", m)
	}
	if len(logs) != 1 || !strings.Contains(logs[0], "failed") {
		t.Fatalf("logs %v", logs)
	}
	if b.due(now.Add(10*time.Minute)) || !b.due(now.Add(31*time.Minute)) {
		t.Fatal("retry spacing wrong")
	}
	// Non-gzip output is rejected too.
	b.cfg.command = func(ctx context.Context) *exec.Cmd { return exec.CommandContext(ctx, "echo", "hi") }
	if _, err := b.fetch(context.Background(), now); err == nil {
		t.Fatal("accepted a non-gzip archive")
	}
}

func TestPushLedgersRefusesPublicRepo(t *testing.T) {
	dir := t.TempDir()
	for _, args := range [][]string{{"init", "-q"}, {"remote", "add", "origin", "git@github.com:x/piquant-live.git"}} {
		if out, err := exec.Command("git", append([]string{"-C", dir}, args...)...).CombinedOutput(); err != nil {
			t.Fatalf("%v: %s", err, out)
		}
	}
	b := &backupRunner{cfg: BackupConfig{GitDir: dir}}
	err := b.pushLedgers(context.Background(), "none.tar.gz", time.Now())
	if err == nil || !strings.Contains(err.Error(), "refusing") {
		t.Fatalf("err = %v", err)
	}
}

func TestMirrorOncePerDayRetriesAndAlerts(t *testing.T) {
	dest := t.TempDir()
	runs, alerts := 0, 0
	fail := true
	b := &backupRunner{
		cfg: BackupConfig{Hour: 3, MirrorRemote: "piquant-collect", MirrorDest: filepath.Join(dest, "m"),
			Alert: func(key, _, _ string) {
				if key == "mirror" {
					alerts++
				}
			},
			mirrorCommand: func(ctx context.Context) *exec.Cmd {
				runs++
				if fail {
					return exec.CommandContext(ctx, "sh", "-c", "echo down >&2; exit 12")
				}
				return exec.CommandContext(ctx, "true")
			}},
		logf: func(string, ...any) {},
	}
	now := time.Date(2026, 11, 13, 2, 0, 0, 0, time.Local)
	b.mirrorTick(context.Background(), now) // before the hour
	if runs != 0 {
		t.Fatal("ran before the backup hour")
	}
	now = now.Add(2 * time.Hour)
	b.mirrorTick(context.Background(), now)
	b.mirrorTick(context.Background(), now.Add(10*time.Minute)) // too soon to retry
	if runs != 1 || alerts != 1 {
		t.Fatalf("runs %d alerts %d after a failure", runs, alerts)
	}
	fail = false
	b.mirrorTick(context.Background(), now.Add(31*time.Minute))
	b.mirrorTick(context.Background(), now.Add(3*time.Hour)) // done for today
	if runs != 2 {
		t.Fatalf("runs %d, want 2", runs)
	}
	b.mirrorTick(context.Background(), now.Add(24*time.Hour))
	if runs != 3 {
		t.Fatalf("runs %d, want 3 on the next day", runs)
	}
	if _, err := os.Stat(filepath.Join(dest, "m")); err != nil {
		t.Fatal("mirror dest not created")
	}
}

func TestMirrorCommandArgs(t *testing.T) {
	b := &backupRunner{cfg: BackupConfig{Host: "pi", MirrorRemote: "piquant-collect",
		MirrorPaths: []string{"ticks", "book"}, MirrorDest: "/x"}}
	got := strings.Join(b.mirrorCmd(context.Background()).Args, " ")
	today := time.Now().UTC().Format("2006-01-02") + ".jsonl.gz"
	if !strings.Contains(got, "pi:piquant-collect/ticks pi:piquant-collect/book /x/") ||
		!strings.Contains(got, "BatchMode=yes") || !strings.Contains(got, "--ignore-missing-args") ||
		!strings.Contains(got, "--backup-dir=/x-replaced/") || strings.Contains(got, "--ignore-existing") || !strings.Contains(got, "--exclude="+today) ||
		strings.Contains(got, "--delete") {
		t.Fatalf("args %q", got)
	}
}

func TestBackupLedgerDueRetriesAfterFailure(t *testing.T) {
	dest := t.TempDir()
	now := time.Date(2026, 11, 14, 4, 0, 0, 0, time.Local)
	_ = os.WriteFile(filepath.Join(dest, "2026-11-14.tar.gz"), []byte{0x1f, 0x8b}, 0o644)

	b := &backupRunner{
		cfg: BackupConfig{Dest: dest, Hour: 3, GitDir: t.TempDir()},
	}
	if !b.ledgerDue(now) {
		t.Fatal("expected ledgerDue=true when archive exists and ledgerDay unset")
	}
	// Simulate a failed attempt: ledgerTry is set, ledgerDay remains empty.
	b.ledgerTry = now
	if b.ledgerDue(now.Add(10 * time.Minute)) {
		t.Fatal("expected ledgerDue=false before 30m retry window")
	}
	if !b.ledgerDue(now.Add(31 * time.Minute)) {
		t.Fatal("expected ledgerDue=true after 30m retry window")
	}
	// Once succeeded, ledgerDay is set and it should not run again today.
	b.ledgerDay = now.Format("2006-01-02")
	if b.ledgerDue(now.Add(2 * time.Hour)) {
		t.Fatal("expected ledgerDue=false after ledgerDay is recorded for today")
	}
	// Next day (with archive present) should be due again.
	next := now.Add(24 * time.Hour)
	_ = os.WriteFile(filepath.Join(dest, next.Format("2006-01-02")+".tar.gz"), []byte{0x1f, 0x8b}, 0o644)
	if !b.ledgerDue(next) {
		t.Fatal("expected ledgerDue=true on the next day")
	}
}

// A push that fails after the commit must be retried on the next call, even though nothing new is staged.
func TestPushLedgersRetriesAFailedPush(t *testing.T) {
	root := t.TempDir()
	run := func(args ...string) {
		t.Helper()
		if out, err := exec.Command(args[0], args[1:]...).CombinedOutput(); err != nil {
			t.Fatalf("%v: %v: %s", args, err, out)
		}
	}
	bare, work, src := filepath.Join(root, "remote.git"), filepath.Join(root, "work"), filepath.Join(root, "src")
	run("git", "init", "-q", "--bare", "-b", "main", bare)
	run("git", "init", "-q", "-b", "main", work)
	for _, kv := range [][2]string{{"user.email", "t@t"}, {"user.name", "t"}} {
		run("git", "-C", work, "config", kv[0], kv[1])
	}
	run("git", "-C", work, "remote", "add", "origin", filepath.Join(root, "missing.git"))
	for _, f := range []string{"paper/dryrun_journal.jsonl", "paper/dryrun_state.json", "trend/state.json"} {
		p := filepath.Join(src, f)
		if err := os.MkdirAll(filepath.Dir(p), 0o755); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(p, []byte("{}\n"), 0o644); err != nil {
			t.Fatal(err)
		}
	}
	archive := filepath.Join(root, "a.tar.gz")
	run("tar", "czf", archive, "-C", src, "paper", "trend")

	b := &backupRunner{cfg: BackupConfig{GitDir: work}}
	if err := b.pushLedgers(context.Background(), archive, time.Now()); err == nil {
		t.Fatal("push to a missing remote succeeded")
	}
	run("git", "-C", work, "remote", "set-url", "origin", bare)
	run("git", "-C", work, "config", "push.default", "current")
	if err := b.pushLedgers(context.Background(), archive, time.Now()); err != nil {
		t.Fatal(err)
	}
	if out, err := exec.Command("git", "-C", bare, "log", "--oneline").CombinedOutput(); err != nil || !strings.Contains(string(out), "Pi ledgers") {
		t.Fatalf("remote has no ledger commit: %v %s", err, out)
	}
}

// checkGzip must fully decompress: a header-only/truncated stream is not a good archive.
func TestCheckGzipRejectsTruncated(t *testing.T) {
	dir := t.TempDir()
	var buf bytes.Buffer
	gz := gzip.NewWriter(&buf)
	_, _ = gz.Write([]byte("hello world hello world"))
	_ = gz.Close()
	full := buf.Bytes()
	if err := checkGzip(writeTmp(t, dir, "ok.gz", full)); err != nil {
		t.Fatalf("valid gzip rejected: %v", err)
	}
	if err := checkGzip(writeTmp(t, dir, "cut.gz", full[:len(full)/2])); err == nil {
		t.Fatal("truncated gzip accepted")
	}
	if err := checkGzip(writeTmp(t, dir, "hdr.gz", []byte{0x1f, 0x8b})); err == nil {
		t.Fatal("header-only gzip accepted")
	}
	var empty bytes.Buffer
	egz := gzip.NewWriter(&empty)
	_ = egz.Close()
	if err := checkGzip(writeTmp(t, dir, "empty.gz", empty.Bytes())); err == nil {
		t.Fatal("empty-content gzip accepted")
	}
	var et bytes.Buffer // what tar writes when every path is missing
	etz := gzip.NewWriter(&et)
	_, _ = etz.Write(make([]byte, 10240))
	_ = etz.Close()
	if err := checkGzip(writeTmp(t, dir, "emptytar.gz", et.Bytes())); err == nil {
		t.Fatal("empty tar accepted")
	}
}

func writeTmp(t *testing.T, dir, name string, b []byte) string {
	t.Helper()
	p := filepath.Join(dir, name)
	if err := os.WriteFile(p, b, 0o644); err != nil {
		t.Fatal(err)
	}
	return p
}

// Remote tar exit 1 ("file changed while reading") must not fail the fetch; exit >=2 must.
func TestFetchToleratesTarExit1(t *testing.T) {
	src := t.TempDir()
	if err := os.MkdirAll(filepath.Join(src, "paper"), 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(src, "paper", "dryrun_state.json"), []byte(`{}`), 0o644); err != nil {
		t.Fatal(err)
	}
	archive := filepath.Join(src, "a.tar.gz")
	if out, err := exec.Command("tar", "czf", archive, "-C", src, "paper").CombinedOutput(); err != nil {
		t.Fatalf("%v: %s", err, out)
	}
	script := "cat \"$1\"; rc=$2; [ $rc -le 1 ]"
	b := &backupRunner{cfg: BackupConfig{Dest: t.TempDir(), command: func(ctx context.Context) *exec.Cmd {
		return exec.CommandContext(ctx, "sh", "-c", script, "sh", archive, "1")
	}}}
	if _, err := b.fetch(context.Background(), time.Now()); err != nil {
		t.Fatalf("tar exit 1 rejected: %v", err)
	}
	b.cfg.command = func(ctx context.Context) *exec.Cmd {
		return exec.CommandContext(ctx, "sh", "-c", script, "sh", archive, "2")
	}
	b.cfg.Dest = t.TempDir()
	if _, err := b.fetch(context.Background(), time.Now()); err == nil {
		t.Fatal("tar exit 2 accepted")
	}
	// The real remote command must carry the tolerance.
	b2 := &backupRunner{cfg: BackupConfig{RemoteDir: "piquant-data", Paths: []string{"paper"}}}
	remote := strings.Join(b2.cmd(context.Background()).Args, " ")
	if !strings.Contains(remote, "[ $rc -le 1 ]") {
		t.Fatalf("remote tar lacks exit-1 tolerance: %q", remote)
	}
}

// pushLedgers must refuse when only the PUSH url points at the public repo.
func TestPushLedgersRefusesPublicPushURL(t *testing.T) {
	dir := t.TempDir()
	run := func(args ...string) {
		t.Helper()
		if out, err := exec.Command("git", append([]string{"-C", dir}, args...)...).CombinedOutput(); err != nil {
			t.Fatalf("%v: %s", args, out)
		}
	}
	run("init", "-q")
	run("remote", "add", "origin", filepath.Join(dir, "private.git"))
	run("remote", "set-url", "--push", "origin", "git@github.com:x/piquant-live.git")
	b := &backupRunner{cfg: BackupConfig{GitDir: dir}}
	err := b.pushLedgers(context.Background(), "none.tar.gz", time.Now())
	if err == nil || !strings.Contains(err.Error(), "refusing") {
		t.Fatalf("err = %v, want refusal via push URL", err)
	}
}

// trade_audit.jsonl and exec_hwm.json must be extracted into the ledger repo.
func TestPushLedgersIncludesAuditAndHWM(t *testing.T) {
	root := t.TempDir()
	bare, work, src := filepath.Join(root, "remote.git"), filepath.Join(root, "work"), filepath.Join(root, "src")
	run := func(args ...string) {
		t.Helper()
		if out, err := exec.Command(args[0], args[1:]...).CombinedOutput(); err != nil {
			t.Fatalf("%v: %s", args, out)
		}
	}
	run("git", "init", "-q", "--bare", "-b", "main", bare)
	run("git", "init", "-q", "-b", "main", work)
	for _, kv := range [][2]string{{"user.email", "t@t"}, {"user.name", "t"}} {
		run("git", "-C", work, "config", kv[0], kv[1])
	}
	run("git", "-C", work, "remote", "add", "origin", bare)
	run("git", "-C", work, "config", "push.default", "current")
	for _, f := range []string{"paper/dryrun_journal.jsonl", "paper/trade_audit.jsonl", "paper/exec_hwm.json", "trend/state.json"} {
		p := filepath.Join(src, f)
		if err := os.MkdirAll(filepath.Dir(p), 0o755); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(p, []byte("{}\n"), 0o644); err != nil {
			t.Fatal(err)
		}
	}
	archive := filepath.Join(root, "a.tar.gz")
	run("tar", "czf", archive, "-C", src, "paper", "trend")
	b := &backupRunner{cfg: BackupConfig{GitDir: work}}
	if err := b.pushLedgers(context.Background(), archive, time.Now()); err != nil {
		t.Fatal(err)
	}
	for _, f := range []string{"paper/trade_audit.jsonl", "paper/exec_hwm.json"} {
		if _, err := os.Stat(filepath.Join(work, "pi", f)); err != nil {
			t.Fatalf("%s not in ledger repo: %v", f, err)
		}
	}
}

func TestMirrorReplacedDirIsBesideTheMirror(t *testing.T) {
	wd, _ := os.Getwd()
	for dest, want := range map[string]string{"/x/": "/x-replaced", "/x": "/x-replaced", "m": filepath.Join(wd, "m") + "-replaced"} {
		if got := replacedDir(dest); got != want {
			t.Errorf("replacedDir(%q) = %q, want %q", dest, got, want)
		}
	}
}
