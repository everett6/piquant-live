#!/usr/bin/env bash
# Restore Pi state from a nightly backup archive (backup.go / backup_pi.sh).
#   scripts/restore_pi.sh [--dry-run] ARCHIVE.tar.gz [DEST]
# --dry-run: unpack to a temp dir and validate paper/dryrun_state.json parses; touches nothing.
# Real mode: stops piquant + piquant-collect (if present), unpacks into DEST (default
# ~/piquant-data), validates the state JSON, and leaves services stopped for inspection.
set -euo pipefail

DRY=0
while [ "$#" -gt 0 ]; do
  case "$1" in
    --dry-run) DRY=1; shift ;;
    -h|--help) echo "Usage: $0 [--dry-run] ARCHIVE.tar.gz [DEST]"; exit 0 ;;
    *) break ;;
  esac
done
ARC=${1:?archive path required}
DEST=${2:-$HOME/piquant-data}
[ -s "$ARC" ] || { echo "archive missing or empty: $ARC" >&2; exit 1; }
tar -tzf "$ARC" >/dev/null 2>&1 || { echo "archive unreadable: $ARC" >&2; exit 1; }

validate() {
  local root=$1
  local st="$root/paper/dryrun_state.json"
  if [ -f "$st" ]; then
    python3 -c 'import json,sys; json.load(open(sys.argv[1]))' "$st" \
      || { echo "dryrun_state.json does not parse: $st" >&2; exit 1; }
    echo "validated: $st parses"
  else
    echo "warning: no paper/dryrun_state.json in archive" >&2
  fi
}

if [ "$DRY" = 1 ]; then
  tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
  tar -xzf "$ARC" -C "$tmp"
  validate "$tmp"
  echo "dry-run OK: $ARC would restore into $DEST"
  exit 0
fi

for s in piquant piquant-collect; do
  systemctl is-active --quiet "$s" 2>/dev/null && sudo systemctl stop "$s" || true
done
mkdir -p "$DEST"
tar -xzf "$ARC" -C "$DEST"
sync "$DEST" 2>/dev/null || sync
validate "$DEST"
echo "restored $ARC into $DEST (services left stopped; start with: sudo systemctl start piquant piquant-collect)"
