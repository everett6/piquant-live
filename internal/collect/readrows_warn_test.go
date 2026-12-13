package collect

import (
	"bytes"
	"compress/gzip"
	"encoding/json"
	"log"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

// writeNewsGz writes one gzip member per row (like the recorder) so a corrupt middle member can be spliced in.
func writeNewsGz(t *testing.T, path string, rows []NewsRow) {
	t.Helper()
	if err := os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
		t.Fatal(err)
	}
	var buf bytes.Buffer
	for _, r := range rows {
		b, err := json.Marshal(r)
		if err != nil {
			t.Fatal(err)
		}
		zw := gzip.NewWriter(&buf)
		if _, err := zw.Write(append(b, '\n')); err != nil {
			t.Fatal(err)
		}
		if err := zw.Close(); err != nil {
			t.Fatal(err)
		}
	}
	if err := os.WriteFile(path, buf.Bytes(), 0o644); err != nil {
		t.Fatal(err)
	}
}

// spliceCorruptMember inserts garbage bytes between gzip members (mid-file damage).
func spliceCorruptMember(t *testing.T, path string) {
	t.Helper()
	data, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	// Find the second member header (0x1f 0x8b) after the first member starts.
	idx := bytes.Index(data[10:], []byte{0x1f, 0x8b, 0x08})
	if idx < 0 {
		t.Fatal("no second gzip member in fixture")
	}
	pos := idx + 10
	out := append([]byte{}, data[:pos]...)
	out = append(out, []byte{0x1f, 0x8b, 0x08, 0, 0xde, 0xad, 0xbe, 0xef, 1, 2, 3}...)
	out = append(out, data[pos:]...)
	if err := os.WriteFile(path, out, 0o644); err != nil {
		t.Fatal(err)
	}
}

func captureCollectLog(t *testing.T) *bytes.Buffer {
	t.Helper()
	var buf bytes.Buffer
	old := log.Writer()
	log.SetOutput(&buf)
	t.Cleanup(func() { log.SetOutput(old) })
	return &buf
}

// Mid-file damage in a news day file: rows before the damage still load AND a [COLLECT] WARNING names the file.
// Old code discarded the ReadRows error silently.
func TestNewsTrackerWarnsOnDamagedFile(t *testing.T) {
	dir := t.TempDir()
	newsDir := filepath.Join(dir, "news")
	now := time.Date(2026, 12, 13, 12, 0, 0, 0, time.UTC)
	rows := []NewsRow{
		{ID: "a1", Title: "first", ObservedAt: now},
		{ID: "a2", Title: "second", ObservedAt: now},
		{ID: "a3", Title: "third", ObservedAt: now},
	}
	path := filepath.Join(newsDir, "2026-12-13.jsonl.gz")
	writeNewsGz(t, path, rows)
	spliceCorruptMember(t, path)

	logs := captureCollectLog(t)
	tr := newNewsTracker(newsDir)
	if _, ok := tr.seen["a1"]; !ok {
		t.Fatalf("row before damage lost: seen=%v", tr.seen)
	}
	if !strings.Contains(logs.String(), "[COLLECT] WARNING:") || !strings.Contains(logs.String(), "2026-12-13.jsonl.gz") {
		t.Fatalf("no warning for damaged news file: %q", logs.String())
	}
}

// loadPending and loadDone must warn (not swallow) on damaged files, keeping prefix rows.
func TestLoadPendingAndDoneWarnOnDamagedFiles(t *testing.T) {
	dir := t.TempDir()
	now := time.Date(2026, 12, 13, 12, 0, 0, 0, time.UTC)
	p := filepath.Join(dir, "news", "2026-12-13.jsonl.gz")
	writeNewsGz(t, p, []NewsRow{{ID: "n1", Title: "kept headline", ObservedAt: now}, {ID: "n2", Title: "lost headline", ObservedAt: now}})
	spliceCorruptMember(t, p)

	logs := captureCollectLog(t)
	pending := loadPending(dir, map[string]bool{})
	found := false
	for _, h := range pending {
		if h.title == "kept headline" {
			found = true
		}
	}
	if !found {
		t.Fatalf("prefix headline lost: %+v", pending)
	}
	if !strings.Contains(logs.String(), "[COLLECT] WARNING:") {
		t.Fatalf("loadPending did not warn: %q", logs.String())
	}

	// loadDone: damaged extraction output warns too.
	logs.Reset()
	outDir := t.TempDir()
	ep := filepath.Join(outDir, "2026-12-13.jsonl.gz")
	writeExtractGz(t, ep, []ExtractRow{{ID: "n1", Prompt: PromptVersion}, {ID: "n2", Prompt: PromptVersion}})
	spliceCorruptMember(t, ep)
	done := loadDone(outDir)
	if !done["n1"] {
		t.Fatalf("prefix extraction row lost: %v", done)
	}
	if !strings.Contains(logs.String(), "[COLLECT] WARNING:") {
		t.Fatalf("loadDone did not warn: %q", logs.String())
	}
}

func writeExtractGz(t *testing.T, path string, rows []ExtractRow) {
	t.Helper()
	if err := os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
		t.Fatal(err)
	}
	var buf bytes.Buffer
	for _, r := range rows {
		b, err := json.Marshal(r)
		if err != nil {
			t.Fatal(err)
		}
		zw := gzip.NewWriter(&buf)
		if _, err := zw.Write(append(b, '\n')); err != nil {
			t.Fatal(err)
		}
		if err := zw.Close(); err != nil {
			t.Fatal(err)
		}
	}
	if err := os.WriteFile(path, buf.Bytes(), 0o644); err != nil {
		t.Fatal(err)
	}
}
