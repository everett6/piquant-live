#!/usr/bin/env python3
"""GCP free-trial credit detector & burst-budget guard for PiQuant.

Fail-closed by design: if unconfigured, expired, or below the reserve cushion,
`can-burst` exits 1 so burst VMs are never launched accidentally after credits run out.

Config lives in ~/.config/piquant/gcp_budget.env (copy from deploy/gcp_budget.env.example).
Burst usage is appended to ~/.config/piquant/gcp_burst_log.jsonl via `log-burst`.

Usage:
  scripts/gcp_credit_guard.sh status [--json]
  scripts/gcp_credit_guard.sh can-burst [--hours 2.0]
  scripts/gcp_credit_guard.sh log-burst --hours 1.5 [--rate 0.27] [--label sweep]
"""
import argparse
import datetime as dt
import json
import math
import os
import sys

DEFAULT_CONFIG = os.path.expanduser("~/.config/piquant/gcp_budget.env")
DEFAULT_LOG = os.path.expanduser("~/.config/piquant/gcp_burst_log.jsonl")


def load_env(path: str) -> dict[str, str]:
    cfg: dict[str, str] = {}
    if not os.path.exists(path):
        return cfg
    with open(path, "r", encoding="utf-8") as fh:
        for raw in fh:
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip().removeprefix("export ").strip()
            v = v.strip().strip('"').strip("'")
            cfg[k] = v
    return cfg


def _f(cfg: dict[str, str], key: str, default: float) -> float:
    val = os.environ.get(key, cfg.get(key, "")).strip()
    if not val:
        return default
    x = float(val)
    if not math.isfinite(x) or x < 0:
        raise ValueError(f"invalid {key}={val!r}")
    return x


def load_burst_spend(log_path: str) -> tuple[float, list[str]]:
    if not os.path.exists(log_path):
        return 0.0, []
    total = 0.0
    errors: list[str] = []
    with open(log_path, "r", encoding="utf-8") as fh:
        for i, raw in enumerate(fh, 1):
            raw = raw.strip()
            if not raw:
                continue
            try:
                rec = json.loads(raw)
                if not isinstance(rec, dict):
                    errors.append(f"burst log line {i}: expected JSON object")
                    continue
                cost = float(rec.get("cost_usd", 0.0))
                if not math.isfinite(cost) or cost < 0:
                    errors.append(f"burst log line {i}: invalid cost_usd")
                    continue
                total += cost
            except (ValueError, TypeError):
                errors.append(f"burst log line {i}: corrupt JSON")
    return total, errors


def evaluate(config_path: str, log_path: str, today: dt.date | None = None, req_hours: float = 0.0) -> dict:
    today = today or dt.datetime.now(dt.timezone.utc).date()
    cfg = load_env(config_path)
    start_s = os.environ.get("GCP_TRIAL_START", cfg.get("GCP_TRIAL_START", "")).strip()
    if not start_s:
        return {
            "configured": False,
            "allow_burst": False,
            "reason": f"not configured (copy deploy/gcp_budget.env.example to {config_path})",
        }

    total_usd = _f(cfg, "GCP_CREDIT_TOTAL_USD", 300.0)
    trial_days = int(_f(cfg, "GCP_TRIAL_DAYS", 90.0))
    reserve_usd = _f(cfg, "GCP_RESERVE_USD", 25.0)
    monthly_base_usd = _f(cfg, "GCP_EST_MONTHLY_BASE_USD", 6.0)
    rate_per_hr = _f(cfg, "GCP_BURST_COST_PER_HR_USD", 0.27)
    manual_spent = _f(cfg, "GCP_SPENT_USD", 0.0)

    start_date = dt.date.fromisoformat(start_s)
    end_date = start_date + dt.timedelta(days=trial_days)
    days_elapsed = max(0, (today - start_date).days)
    days_remaining = (end_date - today).days

    if not math.isfinite(req_hours) or req_hours < 0:
        return {
            "configured": True,
            "allow_burst": False,
            "reason": f"invalid requested hours: {req_hours!r}",
        }

    base_spent = min(days_elapsed, trial_days) * (monthly_base_usd / 30.0)
    burst_spent, log_errors = load_burst_spend(log_path)
    total_spent = manual_spent + base_spent + burst_spent
    remaining_usd = total_usd - total_spent
    burst_budget_usd = max(0.0, remaining_usd - reserve_usd)
    req_cost = req_hours * rate_per_hr
    max_burst_hours = (burst_budget_usd / rate_per_hr) if rate_per_hr > 0 else 0.0

    warnings = list(log_errors)
    if days_remaining <= 7 and days_remaining > 0:
        warnings.append(f"trial expires in {days_remaining} day(s) ({end_date.isoformat()})")
    if remaining_usd <= reserve_usd:
        warnings.append(f"remaining credits ${remaining_usd:.2f} at/below reserve ${reserve_usd:.2f}")

    if log_errors:
        allow, reason = False, f"corrupt burst log ({log_errors[0]}); failing closed"
    elif days_remaining <= 0:
        allow, reason = False, f"trial expired on {end_date.isoformat()}"
    elif req_hours > 0 and remaining_usd - req_cost < reserve_usd:
        allow = False
        reason = (
            f"requested {req_hours:.2f}h (${req_cost:.2f}) would drop remaining "
            f"${remaining_usd:.2f} below reserve ${reserve_usd:.2f}"
        )
    elif burst_budget_usd <= 0:
        allow, reason = False, f"no burst budget above reserve (${remaining_usd:.2f} <= ${reserve_usd:.2f})"
    else:
        allow = True
        reason = f"${burst_budget_usd:.2f} available above reserve ({max_burst_hours:.1f}h @ ${rate_per_hr:.2f}/hr)"

    return {
        "configured": True,
        "allow_burst": allow,
        "reason": reason,
        "warnings": warnings,
        "trial_start": start_date.isoformat(),
        "trial_end": end_date.isoformat(),
        "days_elapsed": days_elapsed,
        "days_remaining": days_remaining,
        "credit_total_usd": round(total_usd, 2),
        "manual_spent_usd": round(manual_spent, 2),
        "est_base_spent_usd": round(base_spent, 2),
        "logged_burst_spent_usd": round(burst_spent, 2),
        "remaining_usd": round(remaining_usd, 2),
        "reserve_usd": round(reserve_usd, 2),
        "burst_budget_usd": round(burst_budget_usd, 2),
        "rate_per_hr_usd": round(rate_per_hr, 4),
        "max_burst_hours": round(max_burst_hours, 2),
    }


def log_burst(config_path: str, log_path: str, hours: float, rate: float | None, label: str) -> dict:
    if not math.isfinite(hours) or hours <= 0:
        raise ValueError("--hours must be finite and > 0")
    cfg = load_env(config_path)
    use_rate = rate if rate is not None else _f(cfg, "GCP_BURST_COST_PER_HR_USD", 0.27)
    if not math.isfinite(use_rate) or use_rate < 0:
        raise ValueError("--rate must be finite and >= 0")
    rec = {
        "timestamp_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "hours": round(hours, 4),
        "rate_usd_per_hr": round(use_rate, 4),
        "cost_usd": round(hours * use_rate, 4),
        "label": label,
    }
    os.makedirs(os.path.dirname(log_path) or ".", exist_ok=True)
    with open(log_path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec) + "\n")
    return rec


def main() -> int:
    ap = argparse.ArgumentParser(description="GCP credit detector and burst-budget guard")
    ap.add_argument("--config", default=DEFAULT_CONFIG)
    ap.add_argument("--log", default=DEFAULT_LOG)
    sub = ap.add_subparsers(dest="cmd")

    p_st = sub.add_parser("status")
    p_st.add_argument("--json", action="store_true")

    p_cb = sub.add_parser("can-burst")
    p_cb.add_argument("--hours", type=float, default=1.0)

    p_lb = sub.add_parser("log-burst")
    p_lb.add_argument("--hours", type=float, required=True)
    p_lb.add_argument("--rate", type=float, default=None)
    p_lb.add_argument("--label", default="burst")

    args = ap.parse_args()
    cmd = args.cmd or "status"

    if cmd == "log-burst":
        rec = log_burst(args.config, args.log, args.hours, args.rate, args.label)
        print(json.dumps(rec))
        return 0

    req_hours = args.hours if cmd == "can-burst" else 0.0
    res = evaluate(args.config, args.log, req_hours=req_hours)

    if cmd == "status" and getattr(args, "json", False):
        print(json.dumps(res, indent=2))
        return 0 if res.get("allow_burst") else 1

    verdict = "ALLOW_BURST" if res["allow_burst"] else "DENY_BURST"
    print(f"GCP credit guard: {verdict} — {res['reason']}")
    if res.get("configured"):
        print(
            f"  trial: {res['trial_start']} -> {res['trial_end']} ({res['days_remaining']}d left) | "
            f"remaining: ${res['remaining_usd']:.2f} / ${res['credit_total_usd']:.2f} "
            f"(reserve ${res['reserve_usd']:.2f}, base ${res['est_base_spent_usd']:.2f}, "
            f"bursts ${res['logged_burst_spent_usd']:.2f}, manual ${res['manual_spent_usd']:.2f})"
        )
        for w in res.get("warnings") or []:
            print(f"  WARNING: {w}")
    return 0 if res["allow_burst"] else 1


if __name__ == "__main__":
    sys.exit(main())
