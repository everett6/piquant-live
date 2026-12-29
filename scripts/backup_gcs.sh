#!/usr/bin/env bash
# Opt-in Google Cloud Storage (GCS) backup for PiQuant backups and completed daily market logs.
# Does NOTHING unless configured via ~/.config/piquant/gcs.env (or GCS_BUCKET / GCS_REMOTE env vars).
# Never deletes local files, never touches today's active UTC log files, and refuses to upload
# any backup tarball containing .config/piquant (API keys / secrets).
#
# Usage:
#   scripts/backup_gcs.sh [--dry-run] [--if-configured] [--source <dir>] [--backups <dir>]
#
# Enable later (optional):
#   cp deploy/gcs.env.example ~/.config/piquant/gcs.env   # fill in GCS_BUCKET=gs://<your-bucket>
#   chmod 600 ~/.config/piquant/gcs.env
#   scripts/backup_gcs.sh --dry-run
#   scripts/backup_gcs.sh
set -euo pipefail
export PATH="$HOME/.local/bin:/usr/local/bin:$PATH"

DRY=0
IF_CONFIGURED=0
SOURCE_DIR="$HOME/piquant-collect"
BACKUPS_DIR="$HOME/piquant-backups"
CONFIG_FILE="${GCS_CONFIG:-$HOME/.config/piquant/gcs.env}"

while [ "$#" -gt 0 ]; do
  case "$1" in
    --dry-run) DRY=1; shift ;;
    --if-configured) IF_CONFIGURED=1; shift ;;
    --source)
      [ "$#" -ge 2 ] || { echo "missing argument for --source" >&2; exit 2; }
      SOURCE_DIR="$2"; shift 2 ;;
    --backups)
      [ "$#" -ge 2 ] || { echo "missing argument for --backups" >&2; exit 2; }
      BACKUPS_DIR="$2"; shift 2 ;;
    -h|--help)
      sed -n '2,14p' "$0" | sed 's/^# \{0,1\}//'
      exit 0 ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
done

# Load opt-in config without executing arbitrary shell code.
if [ -f "$CONFIG_FILE" ]; then
  while IFS='=' read -r k v || [ -n "$k" ]; do
    k="${k#"${k%%[![:space:]]*}"}"
    k="${k%"${k##*[![:space:]]}"}"
    [ -z "$k" ] || [[ "$k" == \#* ]] && continue
    v="${v#"${v%%[![:space:]]*}"}"
    v="${v%"${v##*[![:space:]]}"}"
    v="${v#\"}"; v="${v%\"}"
    v="${v#\'}"; v="${v%\'}"
    case "$k" in
      GCS_BUCKET) [ -z "${GCS_BUCKET:-}" ] && GCS_BUCKET="$v" ;;
      GCS_PREFIX) [ -z "${GCS_PREFIX:-}" ] && GCS_PREFIX="$v" ;;
      GCS_REMOTE) [ -z "${GCS_REMOTE:-}" ] && GCS_REMOTE="$v" ;;
    esac
  done < "$CONFIG_FILE"
fi

GCS_BUCKET="${GCS_BUCKET:-}"
GCS_PREFIX="${GCS_PREFIX:-piquant}"
GCS_PREFIX="${GCS_PREFIX#/}"
GCS_PREFIX="${GCS_PREFIX%/}"
GCS_REMOTE="${GCS_REMOTE:-}"

if [ -z "$GCS_BUCKET" ] && [ -z "$GCS_REMOTE" ]; then
  msg="backup_gcs: not configured (create $CONFIG_FILE from deploy/gcs.env.example with GCS_BUCKET=gs://<bucket>)"
  if [ "$IF_CONFIGURED" -eq 1 ]; then
    echo "$msg; skipping"
    exit 0
  fi
  echo "$msg" >&2
  exit 1
fi

if [ -n "$GCS_BUCKET" ] && [[ ! "$GCS_BUCKET" =~ ^gs://[a-z0-9][a-z0-9._-]{1,220}[a-z0-9](/.*)?$ ]]; then
  echo "backup_gcs: invalid GCS_BUCKET: $GCS_BUCKET (expected gs://<bucket-name>)" >&2
  exit 2
fi

DEST_BASE=""
if [ -n "$GCS_REMOTE" ]; then
  REMOTE_NAME="${GCS_REMOTE%:}"
  if [ -n "$GCS_BUCKET" ]; then
    BUCKET_NAME="${GCS_BUCKET#gs://}"
    DEST_BASE="${REMOTE_NAME}:${BUCKET_NAME}/${GCS_PREFIX}"
  else
    DEST_BASE="${REMOTE_NAME}:${GCS_PREFIX}"
  fi
else
  DEST_BASE="${GCS_BUCKET%/}/${GCS_PREFIX}"
fi

# Choose upload backend: rclone if GCS_REMOTE set, else gcloud storage, else gsutil.
BACKEND=""
if [ -n "$GCS_REMOTE" ]; then
  command -v rclone >/dev/null 2>&1 || { echo "backup_gcs: rclone not installed" >&2; exit 1; }
  BACKEND="rclone"
elif command -v gcloud >/dev/null 2>&1; then
  BACKEND="gcloud"
elif command -v gsutil >/dev/null 2>&1; then
  BACKEND="gsutil"
else
  echo "backup_gcs: neither gcloud, gsutil, nor rclone (with GCS_REMOTE) is installed" >&2
  exit 1
fi

TODAY_UTC=$(date -u +%Y-%m-%d)
HOST_TAG=$(hostname -s 2>/dev/null || echo host)

sync_dir() {
  local src="$1" dst="$2" exclude_today="${3:-0}"
  [ -d "$src" ] || return 0
  case "$BACKEND" in
    rclone)
      local flags=(copy --fast-list --transfers 4 --update --exclude '*.part' --exclude '*.merge' --exclude '.git/')
      [ "$exclude_today" -eq 1 ] && flags+=(--exclude "*${TODAY_UTC}*")
      [ "$DRY" -eq 1 ] && flags+=(--dry-run)
      rclone "${flags[@]}" "$src" "$dst"
      ;;
    gcloud)
      local flags=(storage rsync --recursive --no-clobber)
      local ex='.*\.part$|.*\.merge$|.*/\.git/.*'
      [ "$exclude_today" -eq 1 ] && ex="${ex}|.*${TODAY_UTC}.*"
      flags+=("--exclude=$ex")
      [ "$DRY" -eq 1 ] && flags+=(--dry-run)
      gcloud "${flags[@]}" "$src" "$dst"
      ;;
    gsutil)
      local flags=(-m rsync -r -n)
      local ex='.*\.part$|.*\.merge$|.*/\.git/.*'
      [ "$exclude_today" -eq 1 ] && ex="${ex}|.*${TODAY_UTC}.*"
      flags+=(-x "$ex")
      if [ "$DRY" -eq 1 ]; then
        gsutil "${flags[@]}" "$src" "$dst"
      else
        gsutil -m rsync -r -x "$ex" "$src" "$dst"
      fi
      ;;
  esac
}

echo "backup_gcs: backend=$BACKEND host=$HOST_TAG dest=$DEST_BASE dry_run=$DRY"

# 1. Completed daily market/tick/book data (excludes today's active UTC files).
for sub in ticks book ticks_backfill prices news daily_csv; do
  if [ -d "$SOURCE_DIR/$sub" ]; then
    echo "backup_gcs: syncing $SOURCE_DIR/$sub -> $DEST_BASE/$HOST_TAG/collect/$sub"
    sync_dir "$SOURCE_DIR/$sub" "$DEST_BASE/$HOST_TAG/collect/$sub" 1
  fi
done

# 2. Safe Pi backup tarballs (skip unreadable archives and any archive containing .config/piquant).
if [ -d "$BACKUPS_DIR" ]; then
  SAFE_EX=()
  for a in "$BACKUPS_DIR"/*.tar.gz; do
    [ -e "$a" ] || continue
    bn=$(basename "$a")
    names=$(tar -tzf "$a" 2>/dev/null) || {
      echo "backup_gcs: skipping unreadable archive $a" >&2
      SAFE_EX+=("$bn")
      continue
    }
    if grep -qE '(^|/)\.config/piquant(/|$)' <<<"$names"; then
      echo "backup_gcs: skipping key-bearing archive $bn" >&2
      SAFE_EX+=("$bn")
    fi
  done

  if [ "$BACKEND" = "rclone" ]; then
    flags=(copy --fast-list --transfers 4 --update --exclude '.git/' --exclude '*.part' --exclude '*.merge')
    for ex in ${SAFE_EX[@]+"${SAFE_EX[@]}"}; do flags+=(--exclude "/${ex}*"); done
    [ "$DRY" -eq 1 ] && flags+=(--dry-run)
    rclone "${flags[@]}" "$BACKUPS_DIR" "$DEST_BASE/$HOST_TAG/backups"
  else
    for a in "$BACKUPS_DIR"/*.tar.gz "$BACKUPS_DIR"/*.tar.gz.sha256; do
      [ -e "$a" ] || continue
      bn=$(basename "$a")
      skip=0
      for ex in "${SAFE_EX[@]}"; do
        [[ "$bn" == "$ex" || "$bn" == "$ex.sha256" ]] && skip=1 && break
      done
      [ "$skip" -eq 1 ] && continue
      if [ "$DRY" -eq 1 ]; then
        echo "[dry-run] upload $a -> $DEST_BASE/$HOST_TAG/backups/$bn"
      elif [ "$BACKEND" = "gcloud" ]; then
        gcloud storage cp --no-clobber "$a" "$DEST_BASE/$HOST_TAG/backups/$bn"
      else
        gsutil cp -n "$a" "$DEST_BASE/$HOST_TAG/backups/$bn"
      fi
    done
  fi
fi

echo "backup_gcs: done ($DEST_BASE)"
