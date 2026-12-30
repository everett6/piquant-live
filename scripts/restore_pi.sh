#!/usr/bin/env bash
# Restore Pi state from a nightly backup archive (backup.go / backup_pi.sh).
#   scripts/restore_pi.sh [--dry-run] ARCHIVE.tar.gz [DEST]
# Two layouts: backup.go archives hold the inside of piquant-data; backup_pi.sh archives hold piquant-data/,
# piquant-collect/ and PiQuant/ under the home folder (restored there) and etc/ (left out: deploy installs units).
# Unpacks to a temp folder and checks paper/dryrun_state.json before anything is touched. --dry-run stops there.
# Real mode then stops piquant + piquant-collect (if present), copies into DEST (default ~/piquant-data)
# and leaves the services stopped for inspection.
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
  [ -f "$st" ] || { echo "no paper/dryrun_state.json in archive: nothing restored" >&2; exit 1; }
  python3 -c 'import json,sys; json.load(open(sys.argv[1]))' "$st" \
    || { echo "dryrun_state.json does not parse: nothing restored" >&2; exit 1; }
  echo "validated: paper/dryrun_state.json parses"
}

mkdir -p "$(dirname "$DEST")"
tmp=$(mktemp -d "$(dirname "$DEST")/.restore-XXXXXX"); trap 'rm -rf "$tmp"' EXIT  # same disk: /tmp may be small RAM
tar -xzf "$ARC" -C "$tmp"
root=$tmp
[ -d "$tmp/piquant-data" ] && root=$tmp/piquant-data
validate "$root"
if [ "$DRY" = 1 ]; then
  echo "dry-run OK: $ARC would restore into $DEST"
  exit 0
fi

for s in piquant piquant-collect; do
  systemctl is-active --quiet "$s" 2>/dev/null && sudo systemctl stop "$s" || true
done
mkdir -p "$DEST"
cp -a "$root/." "$DEST/"
if [ "$root" != "$tmp" ]; then
  for d in piquant-trend piquant-collect PiQuant; do
    [ -d "$tmp/$d" ] && mkdir -p "$HOME/$d" && cp -a "$tmp/$d/." "$HOME/$d/"
  done
fi
sync
echo "restored $ARC into $DEST (services left stopped; start with: sudo systemctl start piquant piquant-collect)"
