#!/usr/bin/env bash
# Install the cloud recorder (Google Cloud e2-micro, Debian 12, amd64) and connect the Pi to it.
#   VPS=user@203.0.113.7 scripts/deploy_vps.sh
# Steps: build amd64 from the pushed HEAD -> copy binary, vps_slice.py and the unit -> install by atomic rename ->
# restart -> wait 2 min and check that coinbase, binanceus and kraken all stream from Google's address ->
# give the Pi its own key, forced on the server to vps_slice.py (slices and purge only) -> write the Pi's vps.env
# -> test one pull request from the Pi. The Pi pulls nightly in piquant-backfill (ExecStartPre).
# Free tier only if: e2-micro in us-west1/us-central1/us-east1, boot disk "Standard persistent disk" (the console
# defaults to Balanced, about $3/month), 30 GB or less. An ephemeral IP changes on stop/start (not on reboot): then
# fix the VPS= line in the Pi's ~/.config/piquant/vps.env.
set -euo pipefail
: "${VPS:?set VPS=user@host (the cloud VM)}"
cd "$(git rev-parse --show-toplevel)"
. scripts/pi_host.sh
PI=$(pi_host) || { echo "Pi not reachable" >&2; exit 1; }
export PATH="$HOME/.local/go/bin:$PATH"
BR=$(git branch --show-current)
TIP=$(GIT_TERMINAL_PROMPT=0 git ls-remote origin "refs/heads/$BR" | cut -f1)
[ "$TIP" = "$(git rev-parse HEAD)" ] || { echo "refusing: HEAD is not pushed to origin/$BR" >&2; exit 1; }
V=$(git rev-parse --short HEAD)
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT
git archive HEAD | tar -x -C "$WORK/"
( cd "$WORK" && GOOS=linux GOARCH=amd64 CGO_ENABLED=0 go build -trimpath -ldflags "-s -w -X main.version=$V" \
  -o "$WORK/piquant-amd64" ./cmd/piquant )
H=$(sha256sum "$WORK/piquant-amd64" | cut -d' ' -f1)
echo "built $V for amd64 (sha256 ${H:0:12})"

SSH="ssh -o ConnectTimeout=15 -o BatchMode=yes -o StrictHostKeyChecking=accept-new $VPS"
$SSH "mkdir -p piquant-vps"
scp -q -o BatchMode=yes "$WORK/piquant-amd64" "$WORK/scripts/vps_slice.py" "$WORK/deploy/piquant-collect-vps.service" \
  "$VPS:piquant-vps/"
$SSH bash -s "$H" <<'REMOTE'
set -euo pipefail
H=$1; cd ~/piquant-vps
[ "$(sha256sum piquant-amd64 | cut -d' ' -f1)" = "$H" ] || { echo "checksum mismatch after copy" >&2; exit 1; }
command -v python3 >/dev/null || { echo "python3 missing on the VM (Debian 12 ships it)" >&2; exit 1; }
sudo install -m 755 piquant-amd64 /usr/local/bin/piquant.new && sudo mv -f /usr/local/bin/piquant.new /usr/local/bin/piquant
sed "s/__USER__/$USER/g" piquant-collect-vps.service | sudo tee /etc/systemd/system/piquant-collect.service >/dev/null
sudo systemctl daemon-reload && sudo systemctl enable -q piquant-collect && sudo systemctl restart piquant-collect
echo "installed $(/usr/local/bin/piquant version | head -1)"
REMOTE

echo "waiting 2 min for all venues to stream (Binance.US must accept a US Google Cloud address)..."
sleep 120
$SSH python3 - <<'PY'
import calendar, json, os, sys, time
s = json.load(open(os.path.expanduser("~/piquant-collect/ticks_status.json")))
age = time.time() - calendar.timegm(time.strptime(s["updated_at"][:19], "%Y-%m-%dT%H:%M:%S"))
rows = s.get("book_rows", {})
print(f"status {age:.0f}s old, connected {s['connected']}, level2 {s.get('level2')}, "
      f"{sum(v > 0 for v in rows.values())}/{len(rows)} book streams recording")
if age > 120 or not all(s["connected"].values()) or not rows or min(rows.values()) == 0:
    sys.exit("FAILED: the cloud recorder is not streaming every venue; see journalctl -u piquant-collect on the VM")
PY

# The Pi's key: generated on the Pi, allowed on the VM only to run vps_slice.py (no shell, no forwarding).
ssh -o BatchMode=yes "$PI" '[ -f ~/.ssh/id_ed25519_vps ] || ssh-keygen -q -t ed25519 -N "" -C piquant-pi-pull -f ~/.ssh/id_ed25519_vps'
PUB=$(ssh -o BatchMode=yes "$PI" cat .ssh/id_ed25519_vps.pub)
$SSH "bash -s -- '$PUB'" <<'REMOTE'  # quoted: ssh re-splits arguments on spaces
set -euo pipefail
PUB=$1; mkdir -p ~/.ssh && chmod 700 ~/.ssh && touch ~/.ssh/authorized_keys
# rewrite the Pi key's line every run, so an old line with a looser or older forced command cannot survive
{ grep -vF "$PUB" ~/.ssh/authorized_keys || true
  echo "restrict,command=\"python3 $HOME/piquant-vps/vps_slice.py\" $PUB"; } > ~/.ssh/authorized_keys.new
chmod 600 ~/.ssh/authorized_keys.new && mv -f ~/.ssh/authorized_keys.new ~/.ssh/authorized_keys
REMOTE
ssh -o BatchMode=yes "$PI" "mkdir -p ~/.config/piquant && printf 'VPS=%s\n' '$VPS' > ~/.config/piquant/vps.env"
# A real fetch from the Pi: today's BTC trades so far (an empty tar alone is 10240 bytes).
DAY=$($SSH date -u +%F)  # the VM's day, so a run near midnight asks for the file it is writing
N=$(ssh -o BatchMode=yes "$PI" "echo '{\"day\":\"$DAY\",\"windows\":{\"ticks/BTC-USD\":[[0,9e15]]}}' | ssh -i \
  ~/.ssh/id_ed25519_vps -o BatchMode=yes -o StrictHostKeyChecking=accept-new $VPS slice | tar -t | grep -c '^ticks/BTC-USD/' || true")
[ "$N" = 1 ] || { echo "FAILED: the Pi cannot fetch today's BTC-USD trades from the VM with its key" >&2; exit 1; }
echo "OK: cloud recorder $V streaming on $VPS; the Pi fetched today's BTC-USD trades from it"
