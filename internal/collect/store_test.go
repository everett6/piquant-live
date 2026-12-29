package collect

import (
	"encoding/json"
	"os"
	"path/filepath"
	"testing"
	"time"
)

func readCatalog(t *testing.T, dir string) map[string]CatalogEntry {
	t.Helper()
	b, err := os.ReadFile(filepath.Join(dir, "catalog.json"))
	if err != nil {
		t.Fatalf("read catalog.json: %v", err)
	}
	var cat map[string]CatalogEntry
	if err := json.Unmarshal(b, &cat); err != nil {
		t.Fatalf("unmarshal catalog.json: %v", err)
	}
	return cat
}

func TestDailyStoreCatalog(t *testing.T) {
	dir := t.TempDir()
	s, err := newDailyStore(dir)
	if err != nil {
		t.Fatalf("newDailyStore: %v", err)
	}

	// Empty flush should not create catalog.json.
	if err := s.Flush(); err != nil {
		t.Fatalf("empty Flush: %v", err)
	}
	if _, err := os.Stat(filepath.Join(dir, "catalog.json")); !os.IsNotExist(err) {
		t.Fatalf("expected no catalog.json after empty flush, got err=%v", err)
	}

	t1 := time.Date(2026, 12, 29, 10, 0, 0, 0, time.UTC)
	t2 := time.Date(2026, 12, 29, 10, 0, 5, 0, time.UTC)
	day := "2026-12-29"

	if err := s.Add(t2, map[string]any{"n": 2}); err != nil {
		t.Fatalf("Add t2: %v", err)
	}
	if err := s.Add(t1, map[string]any{"n": 1}); err != nil {
		t.Fatalf("Add t1: %v", err)
	}
	if err := s.Flush(); err != nil {
		t.Fatalf("Flush 1: %v", err)
	}

	cat := readCatalog(t, dir)
	e, ok := cat[day]
	if !ok {
		t.Fatalf("missing catalog entry for %s", day)
	}
	if e.Day != day {
		t.Fatalf("Day = %q, want %q", e.Day, day)
	}
	if e.SchemaVersion != 1 {
		t.Fatalf("SchemaVersion = %d, want 1", e.SchemaVersion)
	}
	if e.Rows != 2 {
		t.Fatalf("Rows = %d, want 2", e.Rows)
	}
	if e.Bytes <= 0 {
		t.Fatalf("Bytes = %d, want > 0", e.Bytes)
	}
	if e.FirstTS != t1.UnixMilli() || e.LastTS != t2.UnixMilli() {
		t.Fatalf("ts = [%d, %d], want [%d, %d]", e.FirstTS, e.LastTS, t1.UnixMilli(), t2.UnixMilli())
	}
	if e.UpdatedAt.IsZero() {
		t.Fatalf("UpdatedAt is zero")
	}
	prevBytes := e.Bytes

	// Second flush on the same day accumulates rows, updates bytes and last_ts.
	t3 := time.Date(2026, 12, 29, 10, 1, 0, 0, time.UTC)
	if err := s.Add(t3, map[string]any{"n": 3}); err != nil {
		t.Fatalf("Add t3: %v", err)
	}
	if err := s.Flush(); err != nil {
		t.Fatalf("Flush 2: %v", err)
	}

	cat = readCatalog(t, dir)
	e = cat[day]
	if e.Rows != 3 {
		t.Fatalf("Rows after flush 2 = %d, want 3", e.Rows)
	}
	if e.Bytes <= prevBytes {
		t.Fatalf("Bytes after flush 2 = %d, want > %d", e.Bytes, prevBytes)
	}
	if e.FirstTS != t1.UnixMilli() || e.LastTS != t3.UnixMilli() {
		t.Fatalf("ts after flush 2 = [%d, %d], want [%d, %d]", e.FirstTS, e.LastTS, t1.UnixMilli(), t3.UnixMilli())
	}
}

func TestDailyStoreCatalogRebuildsOnCorrupt(t *testing.T) {
	dir := t.TempDir()
	if err := os.WriteFile(filepath.Join(dir, "catalog.json"), []byte("{not json"), 0o644); err != nil {
		t.Fatalf("seed corrupt catalog: %v", err)
	}
	s, err := newDailyStore(dir)
	if err != nil {
		t.Fatalf("newDailyStore: %v", err)
	}
	ts := time.Date(2026, 12, 29, 12, 0, 0, 0, time.UTC)
	if err := s.Add(ts, map[string]any{"ok": true}); err != nil {
		t.Fatalf("Add: %v", err)
	}
	if err := s.Flush(); err != nil {
		t.Fatalf("Flush: %v", err)
	}
	cat := readCatalog(t, dir)
	e := cat["2026-12-29"]
	if e.SchemaVersion != 1 || e.Rows != 1 || e.FirstTS != ts.UnixMilli() || e.LastTS != ts.UnixMilli() || e.Bytes <= 0 {
		t.Fatalf("unexpected rebuilt entry: %+v", e)
	}
}
