#!/usr/bin/env bash
# Build the arm64 binary from the current commit and install it on the Pi, safely.
# Written after the 2026-11-13 outage: a hard reset right after an install left a 0-byte binary and both Pi services
# down for 18 hours (research/NEXT_TESTS.md).
#   scripts/deploy_pi.sh             # install, restart the paper engine only (the recorder keeps its old process)
#   scripts/deploy_pi.sh --collect   # also restart the tick recorder (a gap of a few seconds in the recording)
#   scripts/deploy_pi.sh --dry-run   # build, copy, checksum and import check only; nothing is installed or restarted
#   PI=everett@192.168.0.109 scripts/deploy_pi.sh   # otherwise scripts/pi_host.sh finds it
# Steps: build a clean export of the pushed HEAD -> copy -> sync -> sha256 on the Pi's disk -> import check of the
# nightly Python files in a side folder -> keep the old binary ->
# install by atomic rename -> sync -> sha256 again -> restart -> check both services, the recorder and the engine's
# live market data for 90 s -> roll back to the old binary if any check fails.
set -euo pipefail
COLLECT=0; DRY=0
for a in "$@"; do
  case "$a" in
    --collect) COLLECT=1 ;;
    --dry-run) DRY=1 ;;
    *) echo "unknown option: $a" >&2; exit 2 ;;
  esac
done
cd "$(git rev-parse --show-toplevel)"
. scripts/pi_host.sh
PI=$(pi_host) || { echo "Pi not reachable (tried \$PI, raspberrypi.local, the cached and the old address); power-cycle it first" >&2; exit 1; }
export PATH="$HOME/.local/go/bin:$PATH"
# The nightly job runs five Python steps in a row; files swapped mid-job would mix two code versions in one night.
case "$(ssh -o BatchMode=yes "$PI" systemctl show -p ActiveState --value piquant-discover)" in
  active|activating|deactivating|reloading) echo "piquant-discover is running on the Pi; deploy after it ends" >&2; exit 1 ;;
esac
# piquant-backfill / piquant-vps-pull run pull_vps_ticks.py + merge/gapfill; swapping their scripts mid-run is the same hazard.
for svc in piquant-backfill piquant-vps-pull; do
  case "$(ssh -o BatchMode=yes "$PI" systemctl show -p ActiveState --value "$svc")" in
    active|activating|deactivating|reloading) echo "$svc is running on the Pi; deploy after it ends" >&2; exit 1 ;;
  esac
done
# The deploy takes a few minutes; one started just before the timer would still be copying files when the job starts.
left=$(ssh -o BatchMode=yes "$PI" 'echo $(( $(date -d "$(systemctl show -p NextElapseUSecRealtime --value piquant-discover.timer)" +%s) - $(date +%s) ))' || echo 99999)
if [ "${left:-99999}" -lt 900 ] 2>/dev/null; then
  echo "piquant-discover starts in ${left}s; deploy after it ends" >&2; exit 1
fi
# Build from a clean export of HEAD, so the binary is exactly a pushed commit: uncommitted work (another session's
# included) neither blocks the deploy nor slips into it.
if ! git diff --quiet HEAD -- cmd internal go.mod go.sum; then
  echo "note: uncommitted changes under cmd/ internal/ or go.mod are NOT included; building HEAD"
fi
# Ask GitHub, not the local tracking ref: with no upstream (or a push to a bare URL) the old @{u} check passed silently.
BR=$(git branch --show-current)
TIP=$(GIT_TERMINAL_PROMPT=0 git ls-remote origin "refs/heads/$BR" | cut -f1) \
  || { echo "refusing: cannot reach origin to check that HEAD is pushed" >&2; exit 1; }
if [ "$TIP" != "$(git rev-parse HEAD)" ]; then
  echo "refusing: HEAD is not the tip of origin/${BR:-<detached>} (${TIP:0:7}); push or pull first, so the Pi runs" \
    "exactly what GitHub has" >&2; exit 1
fi
V=$(git rev-parse --short HEAD)
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT
git archive HEAD | tar -x -C "$WORK/"
OUT=$WORK/piquant-arm64
( cd "$WORK" && GOOS=linux GOARCH=arm64 CGO_ENABLED=0 go build -trimpath -ldflags "-s -w -X main.version=$V" -o "$OUT" ./cmd/piquant )
H=$(sha256sum "$OUT" | cut -d' ' -f1)
SIZE=$(stat -c %s "$OUT")
[ "$SIZE" -gt 1000000 ] || { echo "refusing: built binary is only $SIZE bytes" >&2; exit 1; }
echo "built $V ($SIZE bytes, sha256 ${H:0:12})"

SSH="ssh -o ConnectTimeout=10 -o BatchMode=yes $PI"  # never wait at a password prompt
echo "before: $($SSH 'systemctl is-active piquant piquant-collect | tr "\n" " "; /usr/local/bin/piquant version 2>/dev/null | head -1')"
scp -q -o BatchMode=yes "$OUT" "$PI:/tmp/piquant.new"
$SSH "sync; test \"\$(sha256sum /tmp/piquant.new | cut -d' ' -f1)\" = '$H' && /tmp/piquant.new version | head -1 | grep -q '$V'" \
  || { echo "FAILED: the copy on the Pi does not match the build; nothing was installed" >&2; exit 1; }
echo "copy verified on the Pi's disk"
# Put the nightly Python files together, copy them to a side folder on the Pi and check there that they import. The
# live files are replaced at the very end, so a broken import changes nothing on the Pi.
# Entry points the Pi runs; every local module they import (transitively) is synced with them, so a new
# import can never be left behind.
# run_round17/18 are the 2026-12-09 tick tests: the Pi must run the committed copies (sync_pi.sh is gone). Not dq_ticks:
# it runs on import (no __main__ guard), so the import check below would execute it.
ENTRY="auto_discover feature_store multimodal_features micro_news_features refresh_daily_csv shadow_paper_eval resting_paper decay_cusum mft_lft_fund quantum_meta_alpha fast_universal_alpha run_round56 hrp_hurst_alpha kalman_yz_alpha run_round57 run_round17 run_round18 paper87"
mapfile -t SYNC < <(cd "$WORK/research/quant_lab" && python3 - $ENTRY <<'PY'
import ast, os, sys
local = {f[:-3] for f in os.listdir(".") if f.endswith(".py")}
seen, todo = set(), list(sys.argv[1:])
while todo:
    m = todo.pop()
    if m in seen:
        continue
    seen.add(m)
    for n in ast.walk(ast.parse(open(m + ".py").read())):
        if isinstance(n, ast.Import):
            names = [a.name for a in n.names]
        elif isinstance(n, ast.ImportFrom) and n.module and not n.level:
            names = [n.module]
        else:
            continue
        todo += [x.split(".")[0] for x in names if x.split(".")[0] in local]
for m in sorted(seen):
    print(f"{m}.py")
PY
)
TREE=$WORK/pi-tree/research/quant_lab
mkdir -p "$TREE/oe_engine" "$TREE/oe_engine87" "$TREE/data" "$TREE/results" "$WORK/pi-tree/scripts"
(cd "$WORK/research/quant_lab" && cp "${SYNC[@]}" "$TREE/")
# PREREG87's paper step: the program sandbox and the two rules it records (subfolders the import walk cannot see).
cp "$WORK/research/quant_lab/oe_engine/sandbox.py" "$TREE/oe_engine/"
cp "$WORK"/research/quant_lab/oe_engine87/*_program.py "$TREE/oe_engine87/"
# Frozen pre-holdout candles of coins the owner does not trade (auto_discover Gate 5).
cp "$WORK"/research/quant_lab/data/*_1D.csv "$TREE/data/"
if [ -f "$WORK/research/quant_lab/results/micro_tox_mlp.npz" ]; then
  cp "$WORK/research/quant_lab/results/micro_tox_mlp.npz" "$TREE/results/"
fi
# The nightly cloud-recorder pull (piquant-backfill ExecStartPre) and the merge it uses.
cp "$WORK/scripts/pull_vps_ticks.py" "$WORK/scripts/merge_desktop_ticks.py" "$WORK/pi-tree/scripts/"
STAGE='PiQuant/.deploy-stage'
$SSH "mkdir -p ~/$STAGE ~/PiQuant/piquant-live"
rsync -rq --delete -e "ssh -o BatchMode=yes" "$WORK/pi-tree/" "$PI:$STAGE/"
# The nightly piquant-discover job runs these: if they don't import, stop here, not at 16:35.
PYBIN='~/prereg22-env/bin/python3 -B'
if ! $SSH "cd ~/$STAGE/research/quant_lab && $PYBIN -c 'import auto_discover, shadow_paper_eval, refresh_daily_csv, resting_paper, paper87' && $PYBIN -c 'import sys; sys.path.insert(0, \"../../scripts\"); import pull_vps_ticks, merge_desktop_ticks'"; then
  echo "FAILED: the nightly research scripts do not import on the Pi; nothing was installed" >&2
  exit 1
fi
# Other entry points are run by hand; report the ones that can't import (e.g. scipy is not installed there).
for m in $ENTRY; do
  $SSH "cd ~/$STAGE/research/quant_lab && $PYBIN -c 'import $m'" >/dev/null 2>&1 || echo "warning: $m does not import on the Pi"
done
echo "nightly Python scripts import on the Pi"
if [ "$DRY" = 1 ]; then echo "dry run: nothing installed"; exit 0; fi

UNITS="piquant"; [ "$COLLECT" = 1 ] && UNITS="piquant piquant-collect"
$SSH "COLLECT=$COLLECT UNITS='$UNITS' H='$H' V='$V' bash -s" <<'REMOTE'
set -u
trap '' HUP PIPE  # if the ssh link drops mid-check, keep going so the rollback still runs
BIN=/usr/local/bin/piquant
PREV=$BIN.rollback
fresh() {  # tick recorder status under 150 s old; after a recorder restart, also newer than it, all venues connected
  python3 - "$T0" "$COLLECT" <<'PY'
import datetime, json, os, sys
try:
    s = json.load(open(os.path.expanduser("~/piquant-collect/ticks_status.json")))
    t = datetime.datetime.fromisoformat(s["updated_at"][:26].rstrip("Z") + "+00:00")
except (OSError, ValueError, KeyError):
    sys.exit(1)
ok = (datetime.datetime.now(datetime.timezone.utc) - t).total_seconds() < 150
if sys.argv[2] == "1":
    c = s.get("connected") or {}
    ok = ok and t.timestamp() > float(sys.argv[1]) and bool(c) and all(c.values())
sys.exit(0 if ok else 1)
PY
}
live() {  # engine state saved since the restart and within 15 s, with real exchange data flowing
  python3 - "$T0" <<'PY'
import json, os, sys, time
p = os.path.expanduser("~/piquant-data/paper/dryrun_state.json")
try:
    m = os.path.getmtime(p)  # the engine saves every 5 s; a stale file means it stopped saving
    ok = m > max(float(sys.argv[1]), time.time() - 15) and json.load(open(p)).get("data_source") == "live"
except (OSError, ValueError):
    ok = False
sys.exit(0 if ok else 1)
PY
}
healthy() {  # NRestarts unchanged: a crash-looping engine can look active between polls
  [ "$(systemctl show -p NRestarts --value piquant)" = "$R0" ] && [ "$(systemctl is-active piquant)" = active ] && [ "$(systemctl is-active piquant-collect)" = active ] && fresh && live
}
if [ -s "$BIN" ]; then
  if [ "$(sha256sum "$BIN" | cut -d' ' -f1)" = "$H" ]; then
    echo "note: current binary already matches this build; keeping existing rollback copy"
  elif ! "$BIN" version >/dev/null 2>&1; then
    echo "warning: current binary does not run; keeping the existing rollback copy"
  else
    sudo cp -p "$BIN" "$PREV.new" && sync && sudo mv -f "$PREV.new" "$PREV" && sync \
      || { echo "FAILED: cannot keep a rollback copy; nothing was installed"; exit 1; }
  fi
else
  echo "warning: current binary is empty, no rollback copy"
fi
sudo install -m 755 /tmp/piquant.new "$BIN.new" && sync && sudo mv -f "$BIN.new" "$BIN" && sync
if [ "$(sha256sum "$BIN" | cut -d' ' -f1)" != "$H" ]; then
  echo "FAILED: installed binary does not match; rolling back"
  [ -s "$PREV" ] && sudo cp -p "$PREV" "$BIN.new" && sync && sudo mv -f "$BIN.new" "$BIN" && sync
  exit 1
fi
T0=$(date +%s)
sudo systemctl restart $UNITS
R0=$(systemctl show -p NRestarts --value piquant)
ok=0
for i in $(seq 1 18); do
  sleep 5
  if healthy; then ok=$((ok + 1)); else ok=0; fi
  [ "$ok" -ge 6 ] && break   # healthy for 30 s in a row
done
if [ "$ok" -ge 6 ]; then
  echo "OK: $($BIN version | head -1) installed; piquant and piquant-collect active, recorder fresh"
  echo "rollback copy kept at $PREV"
  exit 0
fi
echo "FAILED health check after restart: $(systemctl is-active piquant piquant-collect | tr '\n' ' ')" \
  "$(grep -o '"data_source": *"[a-z]*"' ~/piquant-data/paper/dryrun_state.json)"
if [ -s "$PREV" ]; then
  sudo cp -p "$PREV" "$BIN.new" && sync && sudo mv -f "$BIN.new" "$BIN" && sync && sudo systemctl restart $UNITS
  sleep 10
  echo "rolled back to $($BIN version | head -1): $(systemctl is-active piquant piquant-collect | tr '\n' ' ')"
fi
exit 1
REMOTE

# Replace the live Python files only after the Go health check passes. --delay-updates: every file lands under a temp
# name and all are renamed at the end, so a power cut never leaves a truncated .py for the 00:35 job.
$SSH "rsync -rq --delay-updates ~/$STAGE/ ~/PiQuant/piquant-live/ && sync && rm -rf ~/$STAGE"
# Unit files are installed by hand, so warn when an installed one has drifted from the repo copy.
UNITFILES=$(cd "$WORK/deploy" && find . \( -name '*.service' -o -name '*.timer' -o -name '*.conf' \) | sed 's|^\./||' | sort)
$SSH "cd /etc/systemd/system && sha256sum $(echo $UNITFILES) 2>/dev/null" | (cd "$WORK/deploy" && sha256sum -c --quiet 2>/dev/null) |
  sed 's/: FAILED$//; s/^/warning: Pi unit differs from deploy\/: /' || true
$SSH "printf '%s\n' '$V' > ~/PiQuant/piquant-live/.synced_commit && sync"
echo "synced research/quant_lab scripts and .synced_commit ($V) to $PI"
