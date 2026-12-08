"""Always-on alpha factory for a dedicated machine (the mini PC). Shadow-paper only: it never places an order.

Once per UTC day, after the daily candle closes, it runs the Pi's nightly steps: refresh the daily CSVs, score the
shadow queue on the new day, update the resting-fill ledger. The rest of the day it runs `auto_discover.py` rounds
until the day's trial budget is spent, rotating generators and seeds. Every candidate still passes auto_discover's
gates, and near-copies of queued ideas are dropped before they cost a trial.

Discovery only ever sees data before lab.DISCOVERY_END, which does not grow, so running faster mostly spends trials
(the DSR bar rises with them). New evidence comes from the shadow queue's forward days, one day per day.

Run one factory only, and take the auto_discover and shadow steps out of the Pi's piquant-discover.service first:
two machines would keep two trial counters and two shadow queues.

It emails the owner (via ~/.config/piquant/alert.env, the same file the Go engine reads; log-only without it) when
the nightly steps fail for 3+ hours, when no discovery round works for 24 hours, and when OpenRouter's free quota
runs out (OpenRouter is then skipped until the next UTC day). Each Monday it also sends a short weekly summary.

  python3 factory.py --budget 100
"""
from __future__ import annotations

import argparse
import datetime as dt
import fcntl
import json
import os
import smtplib
import subprocess
import sys
import time
from email.message import EmailMessage

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
RESULTS = os.path.join(HERE, "results")
STATE = os.path.join(RESULTS, "factory_state.json")
AD_STATE = os.path.join(RESULTS, "auto_discover_state.json")
DAILY_AFTER = dt.time(0, 35)  # UTC, as on the Pi: the day's candle is final by then
MODES = ("llamacpp", "openrouter", "symbolic")
DAILY = (("refresh_daily_csv.py", "--fetch-public"), ("shadow_paper_eval.py",))
DAILY_OPTIONAL = (("resting_paper.py",),)  # allowed to fail, as on the Pi
SHADOW_STATE = os.path.join(RESULTS, "shadow_paper_state.json")
AD_LOG = os.path.join(RESULTS, "auto_discover_log.jsonl")
ALERT_ENV = os.path.expanduser("~/.config/piquant/alert.env")
ALERT_COOLDOWN = dt.timedelta(hours=12)
RATE_LIMITED = 75  # auto_discover.OPENROUTER_RATE_LIMITED, copied so the factory needs no numpy


def plan(now: dt.datetime, st: dict, n_trials: int, budget: int) -> str:
    """'daily' when today's nightly steps are due, 'discover' while today's trial budget lasts, else 'wait'.
    The budget day starts at the trial count first seen that UTC day (a round can overshoot by its batch size)."""
    day = now.date().isoformat()
    if st.get("budget_day") != day:
        st.update(budget_day=day, trials_at_day_start=n_trials)
    if st.get("daily_done") != day and now.time() >= DAILY_AFTER:
        return "daily"
    return "discover" if n_trials - st["trials_at_day_start"] < budget else "wait"


def pick_mode(r: int, st: dict, day: str) -> str:
    """Rotate generators; OpenRouter sits out until st['openrouter_off_until'] (a UTC date) after a 429."""
    modes = [m for m in MODES if m != "openrouter" or st.get("openrouter_off_until", "") <= day]
    return modes[r % len(modes)]


def overdue(now: dt.datetime, st: dict) -> list[tuple[str, str]]:
    """(alert key, subject) for each problem that has lasted too long."""
    out = []
    since = st.get("daily_fail_since")
    if since and now - dt.datetime.fromisoformat(since) > dt.timedelta(hours=3):
        out.append(("daily", f"nightly steps failing since {since[:16]} UTC"))
    last = st.setdefault("last_ok_round", now.isoformat())  # a fresh factory starts the 24 h clock now
    if now - dt.datetime.fromisoformat(last) > dt.timedelta(hours=24):
        out.append(("discover", f"no discovery round has worked since {last[:16]} UTC"))
    return out


def load_alert_env(path: str = ALERT_ENV) -> dict[str, str]:
    """KEY=VALUE lines as internal/alert/alert.go reads them. A missing file gives an unconfigured result."""
    c = {"PIQUANT_SMTP_ADDR": "smtp.gmail.com:587"}
    try:
        with open(path, encoding="utf-8") as fh:
            lines = fh.read().splitlines()
    except OSError:
        lines = []
    for line in map(str.strip, lines):
        k, sep, v = line.partition("=")
        if sep and not line.startswith("#"):
            c[k.strip().removeprefix("export ").strip()] = v.strip().strip("\"'")
    c["PIQUANT_SMTP_PASS"] = c.get("PIQUANT_SMTP_PASS", "").replace(" ", "")  # Google shows it in groups of 4
    c["PIQUANT_ALERT_TO"] = c.get("PIQUANT_ALERT_TO") or c.get("PIQUANT_SMTP_USER", "")
    return c


def send_alert(key: str, subject: str, body: str, st: dict, now: dt.datetime, env_path: str = ALERT_ENV) -> None:
    """Log the alert and email it, at most once per key per 12 h. Never raises: the factory must keep running."""
    last = st.setdefault("alerts", {}).get(key)
    if last and now - dt.datetime.fromisoformat(last) < ALERT_COOLDOWN:
        return
    st["alerts"][key] = now.isoformat()
    print(f"[FACTORY] ALERT {subject}\n{body}", flush=True)
    c = load_alert_env(env_path)
    user, pw = c.get("PIQUANT_SMTP_USER", ""), c["PIQUANT_SMTP_PASS"]
    if not (user and pw):
        print(f"[FACTORY] not emailed: {env_path} is not set up", flush=True)
        return
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = user, c["PIQUANT_ALERT_TO"], f"[PiQuant factory] {subject}"
    msg.set_content(body)
    host, _, port = c["PIQUANT_SMTP_ADDR"].rpartition(":")
    try:
        with smtplib.SMTP(host, int(port), timeout=30) as smtp:
            smtp.starttls()
            smtp.login(user, pw)
            smtp.send_message(msg)
    except (OSError, ValueError) as exc:  # smtplib errors are OSErrors
        print(f"[FACTORY] alert email failed: {exc}", flush=True)


def weekly_body(shadow: dict, log: list[dict], now: dt.datetime) -> str:
    """Shadow-queue health and the last 7 days of discovery, in plain text."""
    cut = (now - dt.timedelta(days=7)).isoformat()
    week = [e for e in log if str(e.get("timestamp_utc", "")) >= cut]
    lines = [f"Shadow queue: {shadow.get('count', 0)} ideas, health {shadow.get('health_counts', {})}",
             "Best by live Sharpe (days, return %, Sharpe, max DD %, health):"]
    top = sorted(shadow.get("candidates", []), key=lambda c: c.get("live_sharpe", 0.0), reverse=True)[:5]
    lines += [f"  {c.get('live_days')}d {c.get('live_return_pct')}% S={c.get('live_sharpe')} "
              f"DD={c.get('live_max_dd_pct')}% {c.get('health')} | {c.get('expr')}" for c in top]
    lines.append(f"Last 7 days: {len(week)} ideas checked, {sum(bool(e.get('accepted')) for e in week)} accepted, "
                 f"{sum('NOVELTY_GATE' in str(e.get('reject_reason')) for e in week)} dropped as near-copies, "
                 f"{sum('TREND_TWIN_GATE' in str(e.get('reject_reason')) for e in week)} as trend copies, "
                 f"{sum('REPEAT_GATE' in str(e.get('reject_reason')) for e in week)} repeats skipped, "
                 f"{sum(bool(e.get('cv_summary')) for e in week)} trials charged.")
    return "\n".join(lines)


def _weekly_summary() -> str:
    try:
        with open(SHADOW_STATE, encoding="utf-8") as fh:
            shadow = json.load(fh)
        with open(AD_LOG, encoding="utf-8") as fh:
            log = [json.loads(line) for line in fh if line.strip()]
    except (OSError, ValueError) as exc:
        return f"summary unavailable: {exc}"
    return weekly_body(shadow, log, dt.datetime.now(dt.timezone.utc))


def _trials() -> int:
    try:
        with open(AD_STATE, encoding="utf-8") as fh:
            return int(json.load(fh)["n_trials"])
    except (OSError, ValueError, KeyError):
        return 0  # no state yet: auto_discover seeds it with INITIAL_TRIALS on its first round


def _save(st: dict) -> None:
    tmp = STATE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(st, fh, indent=1)
    os.replace(tmp, STATE)


def _run(script: str, *args: str) -> int:
    """The script's exit code (-1 on timeout)."""
    cmd = [sys.executable, os.path.join(HERE, script), *args]
    t0 = time.time()
    try:
        rc = subprocess.run(cmd, cwd=REPO, timeout=3600).returncode
    except subprocess.TimeoutExpired:
        rc = -1
    print(f"[FACTORY] {'ok' if rc == 0 else f'FAILED ({rc})'} {script} {' '.join(args)} ({time.time() - t0:.0f}s)",
          flush=True)
    return rc


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--budget", type=int, default=100, help="charged trials per UTC day")
    p.add_argument("--n-candidates", type=int, default=6)
    p.add_argument("--pause", type=int, default=120, help="seconds between discovery rounds")
    p.add_argument("--llama-threads", type=int, default=4)
    a = p.parse_args()
    os.makedirs(RESULTS, exist_ok=True)
    lock = open(os.path.join(RESULTS, "factory.lock"), "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise SystemExit("another factory is running")
    try:
        with open(STATE, encoding="utf-8") as fh:
            st = json.load(fh)
    except (OSError, ValueError):
        st = {}
    while True:
        now = dt.datetime.now(dt.timezone.utc)
        step = plan(now, st, _trials(), a.budget)
        day = now.date().isoformat()
        if step == "daily":
            if all(_run(*s) == 0 for s in DAILY):
                for s in DAILY_OPTIONAL:
                    _run(*s)
                st["daily_done"] = day
                st.pop("daily_fail_since", None)
                week = now.strftime("%G-W%V")
                if now.weekday() == 0 and st.get("weekly_sent") != week:
                    send_alert("weekly", f"weekly summary {week}", _weekly_summary(), st, now)
                    st["weekly_sent"] = week
            else:
                st.setdefault("daily_fail_since", now.isoformat())
                time.sleep(900)  # network or data trouble: retry the day's steps in 15 minutes
        elif step == "discover":
            r = st.get("round", 0)
            mode = pick_mode(r, st, day)
            extra = ("--llama-threads", str(a.llama_threads)) if mode == "llamacpp" else ()
            rc = _run("auto_discover.py", "--mode", mode, "--venue", "spot", "--n-candidates", str(a.n_candidates),
                      "--seed", str(r), *extra)
            if rc == 0:
                st["last_ok_round"] = now.isoformat()
            elif mode == "openrouter" and rc == RATE_LIMITED:
                st["openrouter_off_until"] = (now.date() + dt.timedelta(days=1)).isoformat()
                send_alert("openrouter", "OpenRouter free limit reached",
                           f"OpenRouter refused requests (429). Skipping it until {st['openrouter_off_until']} UTC; "
                           "the local model and the symbolic generator keep running.", st, now)
            st["round"] = r + 1
            time.sleep(a.pause)
        else:
            time.sleep(600)
        for key, subject in overdue(now, st):
            send_alert(key, subject, "See `journalctl -u piquant-factory -n 100` on the mini PC.", st, now)
        _save(st)


if __name__ == "__main__":
    main()
