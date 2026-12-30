#!/usr/bin/env bash
# Install the cloud recorder (Google Cloud e2-micro, Debian 12, amd64) and connect the Pi to it.
# Runs ONLY from 22:50 to 02:10 America/Los_Angeles (around the ~23:00-02:03 PT WiFi-off window), and installs the
# Pi's 02:15 PT transfer timer (piquant-vps-pull.timer) to pull all recorded data back after the cloud stop.
#   VPS=user@203.0.113.7 scripts/deploy_vps.sh
# Steps: build amd64 from the pushed HEAD -> copy binary, vps_slice.py and scheduled units -> install by atomic rename ->
# enable timers (and boot catch-up inside window) -> test live streaming & Pi fetch -> stop cloud recorder if outside window.
# Free tier only if: e2-micro in us-west1/us-central1/us-east1, boot disk "Standard persistent disk" (the console
# defaults to Balanced, about $3/month), 30 GB or less. NOT free: the external IPv4 address ($0.005/hour after one
# free hour a month, about $3.65/month on an always-on VM; Google's network pricing page). An ephemeral IP changes on stop/start (not on reboot): then
# fix the VPS= line in the Pi's ~/.config/piquant/vps.env.
set -euo pipefail
: "${VPS:?set VPS=user@host (the cloud VM)}"
cd "$(git rev-parse --show-toplevel)"
. scripts/pi_host.sh
export PATH="$HOME/.local/go/bin:$PATH"
BR=$(git branch --show-current)
TIP=$(GIT_TERMINAL_PROMPT=0 git ls-remote origin "refs/heads/$BR" | cut -f1) \
  || { echo "refusing: cannot reach origin to check that HEAD is pushed" >&2; exit 1; }
[ "$TIP" = "$(git rev-parse HEAD)" ] || { echo "refusing: HEAD is not pushed to origin/$BR" >&2; exit 1; }
V=$(git rev-parse --short HEAD)
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT
git archive HEAD | tar -x -C "$WORK/"
( cd "$WORK" && GOOS=linux GOARCH=amd64 CGO_ENABLED=0 go build -trimpath -ldflags "-s -w -X main.version=$V" \
  -o "$WORK/piquant-amd64" ./cmd/piquant )
H=$(sha256sum "$WORK/piquant-amd64" | cut -d' ' -f1)
echo "built $V for amd64 (sha256 ${H:0:12})"

SSHOPTS="-o ConnectTimeout=15 -o BatchMode=yes -o StrictHostKeyChecking=accept-new"
SSH="ssh $SSHOPTS $VPS"
# The unit's User= and data dir must name the VM's login user, not whoever runs this script on the desktop.
VMUSER=$($SSH whoami) || { echo "cannot reach $VPS" >&2; exit 1; }
[[ $VMUSER =~ ^[a-zA-Z0-9._-]+$ ]] || { echo "refusing: unexpected VM user name: $VMUSER" >&2; exit 1; }
[ "$VMUSER" != root ] || { echo "refusing: log in as a normal user, not root (data goes to /home/<user>)" >&2; exit 1; }
$SSH "mkdir -p piquant-vps"
# shellcheck disable=SC2086  # SSHOPTS is a word list by design
scp -q $SSHOPTS \
  "$WORK/piquant-amd64" \
  "$WORK/scripts/vps_slice.py" \
  "$WORK/deploy/piquant-collect-vps.service" \
  "$WORK/deploy/piquant-collect-vps.timer" \
  "$WORK/deploy/piquant-collect-vps-stop.service" \
  "$WORK/deploy/piquant-collect-vps-stop.timer" \
  "$WORK/deploy/piquant-collect-vps-boot.service" \
  "$VPS:piquant-vps/"
$SSH bash -s "$H" "$VMUSER" <<'REMOTE'
set -euo pipefail
H=$1; VMUSER=$2; cd ~/piquant-vps
[ "$(sha256sum piquant-amd64 | cut -d' ' -f1)" = "$H" ] || { echo "checksum mismatch after copy" >&2; exit 1; }
command -v python3 >/dev/null || { echo "python3 missing on the VM (Debian 12 ships it)" >&2; exit 1; }
[ "$(uname -m)" = x86_64 ] || { echo "VM is $(uname -m); this build is amd64 (pick an e2-micro)" >&2; exit 1; }
[ "$(timedatectl show -p NTPSynchronized --value 2>/dev/null)" = yes ] \
  || echo "WARNING: VM clock not NTP-synced yet; rows are stamped by it (check: timedatectl)" >&2
[ -f /usr/share/zoneinfo/America/Los_Angeles ] || { echo "tzdata missing on VM (America/Los_Angeles required)" >&2; exit 1; }
BIN=/usr/local/bin/piquant
if [ -s "$BIN" ] && [ "$(sha256sum "$BIN" | cut -d' ' -f1)" != "$H" ]; then
  sudo cp -p "$BIN" "$BIN.rollback.new" && sync && sudo mv -f "$BIN.rollback.new" "$BIN.rollback" && sync \
    || { echo "FAILED: cannot keep a rollback copy; nothing was installed" >&2; exit 1; }
fi
sudo install -m 755 piquant-amd64 "$BIN.new" && sync && sudo mv -f "$BIN.new" "$BIN" && sync
[ "$(sha256sum "$BIN" | cut -d' ' -f1)" = "$H" ] || { echo "FAILED: installed binary does not match the build" >&2; exit 1; }
sed "s|__USER__|$VMUSER|g" piquant-collect-vps.service | sudo tee /etc/systemd/system/piquant-collect.service >/dev/null
sudo install -m 644 piquant-collect-vps.timer /etc/systemd/system/piquant-collect.timer
sudo install -m 644 piquant-collect-vps-stop.service /etc/systemd/system/piquant-collect-stop.service
sudo install -m 644 piquant-collect-vps-stop.timer /etc/systemd/system/piquant-collect-stop.timer
sudo install -m 644 piquant-collect-vps-boot.service /etc/systemd/system/piquant-collect-boot.service
sudo systemctl daemon-reload
# Window-only: never run 24/7 via multi-user.target; timers + inside-window boot guard control starts/stops.
sudo systemctl disable -q piquant-collect 2>/dev/null || true
sudo systemctl enable --now -q piquant-collect.timer piquant-collect-stop.timer
sudo systemctl enable -q piquant-collect-boot.service
sudo systemctl restart piquant-collect
sleep 5
if ! systemctl is-active --quiet piquant-collect; then
  echo "FAILED: cloud recorder did not stay up after restart; rolling back" >&2
  if [ -s "$BIN.rollback" ]; then
    sudo cp -p "$BIN.rollback" "$BIN.new" && sync && sudo mv -f "$BIN.new" "$BIN" && sync
    sudo systemctl restart piquant-collect || true
    echo "rolled back to $(/usr/local/bin/piquant version 2>/dev/null | head -1)" >&2
  fi
  exit 1
fi
echo "installed $(/usr/local/bin/piquant version | head -1) (rollback copy kept at $BIN.rollback)"
REMOTE

echo "polling up to 120 s for all venues to stream (Binance.US must accept a US Google Cloud address)..."
$SSH python3 - <<'PY'
import calendar, json, os, sys, time
path = os.path.expanduser("~/piquant-collect/ticks_status.json")
venues = ("coinbase", "binanceus", "kraken")
deadline = time.time() + 120
last, up = "no status file yet", set()
while time.time() < deadline:
    try:
        s = json.load(open(path))
        age = time.time() - calendar.timegm(time.strptime(s["updated_at"][:19], "%Y-%m-%dT%H:%M:%S"))
        conn, rows = s.get("connected") or {}, s.get("book_rows") or {}
        # a status file over 60 s old means the recorder stopped writing: nothing counts as streaming
        up = {v for v in venues if conn.get(v) is True} if age < 60 else set()
        last = (f"status {age:.0f}s old, connected {conn}, level2 {s.get('level2')}, "
                f"{sum(v > 0 for v in rows.values())}/{len(rows)} book streams recording")
        if age < 60 and all(conn.get(v) is True for v in venues) and all(rows.get(k, 0) > 0 for k in rows) and rows:
            print(last)
            print("OK: coinbase, binanceus and kraken all streaming from the VM")
            sys.exit(0)
    except (OSError, ValueError, KeyError, TypeError) as e:
        last = f"status unreadable ({e!r})"
    time.sleep(5)
if up:  # e.g. Binance.US refusing Google's address: the other venues still fill the Pi's holes
    print(f"WARNING after 120 s: only {sorted(up)} streaming, missing {sorted(set(venues) - up)} ({last}); "
          "connecting the Pi anyway, see journalctl -u piquant-collect on the VM")
    sys.exit(0)
sys.exit(f"FAILED after 120 s: no venue is streaming from the VM ({last}); "
         "see journalctl -u piquant-collect on the VM")
PY

# Before the Pi steps, so a failure there cannot leave the VM recording all day.
HM=$($SSH 'TZ=America/Los_Angeles date +%H%M')
if [ "$((10#$HM))" -ge 210 ] && [ "$((10#$HM))" -lt 2250 ]; then
  $SSH 'sudo systemctl stop piquant-collect'
  echo "stopped cloud recorder (outside 22:50-02:10 America/Los_Angeles; timer will start it at 22:50 PT)"
else
  echo "left cloud recorder running (inside 22:50-02:10 America/Los_Angeles; stop timer stops at 02:10 PT)"
fi

# The Pi is needed only from here (it may be off: rerunning this script is safe).
PI=$(pi_host) || { echo "VM installed; Pi not reachable, so rerun this script to connect the Pi" >&2; exit 1; }
# The Pi's key: generated on the Pi, allowed on the VM only to run vps_slice.py (no shell, no forwarding).
ssh -o BatchMode=yes "$PI" '[ -f ~/.ssh/id_ed25519_vps ] || ssh-keygen -q -t ed25519 -N "" -C piquant-pi-pull -f ~/.ssh/id_ed25519_vps'
PUB=$(ssh -o BatchMode=yes "$PI" cat .ssh/id_ed25519_vps.pub)
# An empty or garbled fetch must abort here: `grep -vF ""` below would delete every line of authorized_keys.
# Restrict comment characters so PUB cannot break out of single-quote shell interpolation.
[[ $PUB =~ ^ssh-(ed25519|rsa|ecdsa-sha2-nistp256)[[:space:]][A-Za-z0-9+/=]+([[:space:]][A-Za-z0-9._@:+-]+)?$ ]] \
  || { echo "refusing: unexpected Pi public key: $PUB" >&2; exit 1; }
KEYBODY=$(printf '%s\n' "$PUB" | awk '{print $2}')
[ -n "$KEYBODY" ] || { echo "refusing: empty key body in Pi public key" >&2; exit 1; }
$SSH "bash -s -- '$PUB' '$KEYBODY'" <<'REMOTE'  # quoted: ssh re-splits arguments on spaces
set -euo pipefail
PUB=$1; KEYBODY=$2; mkdir -p ~/.ssh && chmod 700 ~/.ssh && touch ~/.ssh/authorized_keys
# rewrite the Pi key's line every run (matching key body), so an old line with a looser or older forced command cannot survive
{ grep -vF "$KEYBODY" ~/.ssh/authorized_keys || [ $? = 1 ]  # 1 = no other keys; a read error must abort
  echo "restrict,command=\"python3 $HOME/piquant-vps/vps_slice.py\" $PUB"; } > ~/.ssh/authorized_keys.new
chmod 600 ~/.ssh/authorized_keys.new && mv -f ~/.ssh/authorized_keys.new ~/.ssh/authorized_keys
REMOTE
# Write vps.env over stdin (printf %s), never interpolated into a remote shell string.
[[ $VPS =~ ^[A-Za-z0-9._@-]+$ ]] || { echo "refusing: VPS value has unsafe characters: $VPS" >&2; exit 1; }
ssh -o BatchMode=yes "$PI" 'mkdir -p ~/.config/piquant && cat > ~/.config/piquant/vps.env' <<<"VPS=$VPS"
ssh -o BatchMode=yes "$PI" 'sync ~/.config/piquant/vps.env 2>/dev/null || sync'
# Install the Pi's nightly transfer units (02:15 PT + retries) and sync the scripts they invoke.
scp -q $SSHOPTS \
  "$WORK/scripts/pull_vps_ticks.py" \
  "$WORK/scripts/merge_desktop_ticks.py" \
  "$WORK/deploy/piquant-vps-pull.service" \
  "$WORK/deploy/piquant-vps-pull.timer" \
  "$PI:/tmp/"
ssh -o BatchMode=yes "$PI" bash -s <<'REMOTE'
set -euo pipefail
mkdir -p ~/PiQuant/piquant-live/scripts
mv -f /tmp/pull_vps_ticks.py /tmp/merge_desktop_ticks.py ~/PiQuant/piquant-live/scripts/
chmod +x ~/PiQuant/piquant-live/scripts/pull_vps_ticks.py ~/PiQuant/piquant-live/scripts/merge_desktop_ticks.py
sudo install -m 644 /tmp/piquant-vps-pull.service /etc/systemd/system/piquant-vps-pull.service
sudo install -m 644 /tmp/piquant-vps-pull.timer /etc/systemd/system/piquant-vps-pull.timer
rm -f /tmp/piquant-vps-pull.service /tmp/piquant-vps-pull.timer
sudo systemctl daemon-reload && sudo systemctl enable --now -q piquant-vps-pull.timer
REMOTE
# A real fetch from the Pi: today's BTC trades so far (an empty tar alone is 10240 bytes).
DAY=$($SSH date -u +%F)  # the VM's day, so a run near midnight asks for the file it is writing
N=$(ssh -o BatchMode=yes "$PI" "echo '{\"day\":\"$DAY\",\"live\":true,\"windows\":{\"ticks/BTC-USD\":[[0,9e15]]}}' | ssh -i \
  ~/.ssh/id_ed25519_vps -o BatchMode=yes -o StrictHostKeyChecking=accept-new $VPS slice | tar -t | grep -c '^ticks/BTC-USD/' || true")
[ "$N" = 1 ] || { echo "FAILED: the Pi cannot fetch today's BTC-USD trades from the VM with its key" >&2; exit 1; }
echo "OK: cloud recorder $V scheduled 22:50-02:10 PT on $VPS; Pi transfer timer active for 02:15 PT"
