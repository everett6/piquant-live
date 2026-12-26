#!/usr/bin/env bash
# One-screen health check of the data pipeline: Pi services, today's recording, clock, disk, desktop mirror.
#   scripts/pipeline_status.sh     (PI defaults to raspberrypi.local)
set -uo pipefail
SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
if [ -z "${PI:-}" ] && [ -f "$SCRIPT_DIR/pi_host.sh" ]; then
  . "$SCRIPT_DIR/pi_host.sh"
  PI=$(pi_host 2>/dev/null || echo everett@raspberrypi.local)
else
  PI=${PI:-everett@raspberrypi.local}
fi
ok() { printf '  %-28s %s\n' "$1" "$2"; }

echo "Pi ($PI)"
ssh -o ConnectTimeout=10 "$PI" 'bash -s' <<'REMOTE' || echo "  UNREACHABLE"
for s in piquant piquant-collect; do printf "  %-28s %s\n" "service $s" "$(systemctl is-active $s)"; done
for s in piquant-vps-pull piquant-backfill piquant-discover; do  # nightly jobs: a failed night shows here, not only in the journal
  r=$(systemctl show -p Result --value $s); t=$(systemctl show -p ExecMainExitTimestamp --value $s)
  if [ "$(systemctl show -p LoadState --value $s)" = not-found ]; then
    printf "  %-28s %s\n" "last $s" "not installed"
  elif [ -z "$r" ] && [ -z "$t" ]; then
    printf "  %-28s %s\n" "last $s" "never run"
  else
    st=$(systemctl show -p ExecMainStatus --value $s)  # 124 = hit its timeout cap: normal after an outage
    printf "  %-28s %s\n" "last $s" "$r $t$([ "$r" = success ] || { [ "$st" = 124 ] && echo '  capped (rest next night)'; } || echo '  FAILED')"
  fi
done
printf "  %-28s %s\n" "network" "$(ip -br link | awk '$2=="UP"{printf "%s ",$1}')"
printf "  %-28s %s\n" "disk free" "$(df -h ~ | awk 'NR==2{print $4" ("$5" used)"}')"
printf "  %-28s %s\n" "temperature" "$(awk '{printf "%.0f C", $1/1000}' /sys/class/thermal/thermal_zone0/temp)"
printf "  %-28s %s\n" "alert.env" "$(test -s ~/.config/piquant/alert.env && echo present || echo MISSING - alerts go to log only)"
python3 - <<'PY'
import gzip, json, os, time, datetime as dt
c = os.path.expanduser("~/piquant-collect")
day = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")
try:
    st = json.load(open(os.path.join(c, "ticks_status.json")))
    age = time.time() - dt.datetime.fromisoformat(st["updated_at"][:26].rstrip("Z")).replace(
        tzinfo=dt.timezone.utc).timestamp()
    print(f"  {'recorder status age':28s} {age:.0f} s" + ("  STALE" if age > 300 else ""))
    print(f"  {'venues connected':28s} " + " ".join(f"{k}={'up' if v else 'DOWN'}" for k, v in st["connected"].items()))
    gaps = {k: v for k, v in st.get("trade_id_gaps", {}).items() if v}
    print(f"  {'trade-ID gaps (session)':28s} {gaps or 'none'}")
except Exception as e:
    print(f"  {'recorder status':28s} UNREADABLE {e!r}")
vp = os.path.join(c, "vps_pull.json")
if os.path.exists(vp):  # the nightly pull from the cloud recorder (scripts/pull_vps_ticks.py)
    try:
        v = json.load(open(vp))
        if not isinstance(v, dict):
            raise ValueError("vps_pull.json is not an object")
    except (OSError, ValueError) as e:
        print(f"  {'cloud pull':28s} UNREADABLE {e!r}")
        v = None
    if v is not None:
        last = v.get("last") or {}
        vm = v.get("vm") or {}  # written by the purge step: age of the cloud recorder's newest tick file
        if vm:
            age = vm.get("newest_age_s")
            print(f"  {'cloud recorder':28s} newest file {age} s old at {str(vm.get('at', '-'))[:16]}"
                  + ("  STALE" if age is None or age > 90000 else ""))
        staged = v.get("staged") or []
        if staged:
            print(f"  {'cloud staged':28s} {', '.join(staged)} (merges after UTC midnight)")
        if last.get("at"):
            print(f"  {'cloud pull':28s} last {last.get('day', '-')} ({last.get('bytes', 0) / 1e6:.1f} MB)"
                  + (f"  ERROR {v['error']}" if v.get("error") else "")
                  # a changed VM address or a dead timer stops the pull without an error line
                  + ("  STALE" if time.time() - dt.datetime.fromisoformat(last["at"]).timestamp() > 2 * 86400 else ""))
        else:
            print(f"  {'cloud pull':28s} never run" + (f"  ERROR {v['error']}" if v.get("error") else ""))
else:
    print(f"  {'cloud pull':28s} never run")
worst = []
for feed in sorted(os.listdir(os.path.join(c, "book"))):
    p = os.path.join(c, "book", feed, day + ".jsonl.gz")
    if not os.path.exists(p):
        worst.append((feed, "no file today")); continue
    ts, bad = [], ""
    try:
        with gzip.open(p, "rt") as f:
            for line in f:
                ts.append(json.loads(line)["t"])
    except EOFError:
        pass  # the live file's last write is still open
    except (OSError, ValueError, KeyError) as e:  # damage mid-file: the rest of today is unreadable
        bad = f"DAMAGED after {len(ts)} rows ({type(e).__name__}); "
    if not ts:
        worst.append((feed, bad + "no rows today")); continue
    lost = (sum(b - a for a, b in zip(ts, ts[1:]) if b - a > 5000)
            + max(0, time.time() * 1000 - ts[-1] - 300000)) / 60000  # silent since the last row (flushes are ~1/min)
    if lost > 0 or bad:
        worst.append((feed, bad + f"{lost:.1f} min in gaps >5 s"))
print(f"  {'book gaps today (UTC)':28s} " + ("none" if not worst else "; ".join(f"{a}: {b}" for a, b in worst)))
ck = os.path.join(c, "clock_offsets.jsonl")
if os.path.exists(ck):
    last = json.loads(open(ck).read().strip().splitlines()[-1])
    print(f"  {'last clock check':28s} {last['at'][:19]}Z offset {last['offset_ms']:.0f} ms ok={last['ok']}")
PY
REMOTE

echo "Desktop"
m=~/piquant-backups/pi-collect
if [[ -d $m ]]; then
  newest=$(find "$m" -type f -printf '%T@\n' 2>/dev/null | sort -n | tail -1)
  if [[ -n $newest ]]; then
    newest_epoch=${newest%.*}
    age_hours=$(( ($(date +%s) - newest_epoch) / 3600 ))
    ok "tick-data mirror" "$(du -sh "$m" | cut -f1), newest file ${age_hours} h old"
  else
    ok "tick-data mirror" "NO FILES ($m)"
  fi
else
  ok "tick-data mirror" "MISSING ($m)"
fi
ok "collector" "$(systemctl --user is-active piquant-collect)"
ok "last backup line" "$(grep -E '\[BACKUP\]' ~/piquant-collect/collect.log 2>/dev/null | tail -1 | cut -c1-90)"
ok "disk free" "$(df -h ~ | awk 'NR==2{print $4" ("$5" used)"}')"
