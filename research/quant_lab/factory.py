"""Always-on alpha factory for a dedicated machine (the mini PC). Shadow-paper only: it never places an order.

Once per UTC day, after the daily candle closes, it runs the Pi's nightly steps: refresh the daily CSVs, score the
shadow queue on the new day, update the resting-fill ledger. The rest of the day it runs `auto_discover.py` rounds
until the day's trial budget is spent, rotating generators and seeds. Every candidate still passes auto_discover's
gates, and near-copies of queued ideas are dropped before they cost a trial.

Discovery only ever sees data before lab.DISCOVERY_END, which does not grow, so running faster mostly spends trials
(the DSR bar rises with them). New evidence comes from the shadow queue's forward days, one day per day.

Run one factory only, and take the auto_discover and shadow steps out of the Pi's piquant-discover.service first:
two machines would keep two trial counters and two shadow queues.

  python3 factory.py --budget 100
"""
from __future__ import annotations

import argparse
import datetime as dt
import fcntl
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
RESULTS = os.path.join(HERE, "results")
STATE = os.path.join(RESULTS, "factory_state.json")
AD_STATE = os.path.join(RESULTS, "auto_discover_state.json")
DAILY_AFTER = dt.time(0, 35)  # UTC, as on the Pi: the day's candle is final by then
MODES = ("llamacpp", "openrouter", "symbolic")
DAILY = (("refresh_daily_csv.py", "--fetch-public"), ("shadow_paper_eval.py",))
DAILY_OPTIONAL = (("resting_paper.py",),)  # allowed to fail, as on the Pi


def plan(now: dt.datetime, st: dict, n_trials: int, budget: int) -> str:
    """'daily' when today's nightly steps are due, 'discover' while today's trial budget lasts, else 'wait'.
    The budget day starts at the trial count first seen that UTC day (a round can overshoot by its batch size)."""
    day = now.date().isoformat()
    if st.get("budget_day") != day:
        st.update(budget_day=day, trials_at_day_start=n_trials)
    if st.get("daily_done") != day and now.time() >= DAILY_AFTER:
        return "daily"
    return "discover" if n_trials - st["trials_at_day_start"] < budget else "wait"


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


def _run(script: str, *args: str) -> bool:
    cmd = [sys.executable, os.path.join(HERE, script), *args]
    t0 = time.time()
    try:
        ok = subprocess.run(cmd, cwd=REPO, timeout=3600).returncode == 0
    except subprocess.TimeoutExpired:
        ok = False
    print(f"[FACTORY] {'ok' if ok else 'FAILED'} {script} {' '.join(args)} ({time.time() - t0:.0f}s)", flush=True)
    return ok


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
        if step == "daily":
            if all(_run(*s) for s in DAILY):
                for s in DAILY_OPTIONAL:
                    _run(*s)
                st["daily_done"] = now.date().isoformat()
            else:
                time.sleep(900)  # network or data trouble: retry the day's steps in 15 minutes
        elif step == "discover":
            r = st.get("round", 0)
            mode = MODES[r % len(MODES)]
            extra = ("--llama-threads", str(a.llama_threads)) if mode == "llamacpp" else ()
            _run("auto_discover.py", "--mode", mode, "--venue", "spot", "--n-candidates", str(a.n_candidates),
                 "--seed", str(r), *extra)
            st["round"] = r + 1
            time.sleep(a.pause)
        else:
            time.sleep(600)
        _save(st)


if __name__ == "__main__":
    main()
