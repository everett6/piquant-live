import datetime as dt
import importlib.util
import os
import sys

SCRIPT = os.path.join(os.path.dirname(__file__), "gcp_credit_guard.py")
spec = importlib.util.spec_from_file_location("gcp_credit_guard", SCRIPT)
MOD = importlib.util.module_from_spec(spec)
sys.modules["gcp_credit_guard"] = MOD
spec.loader.exec_module(MOD)


def _write_cfg(path, **overrides):
    vals = {
        "GCP_CREDIT_TOTAL_USD": "300",
        "GCP_TRIAL_START": "2026-12-29",
        "GCP_TRIAL_DAYS": "90",
        "GCP_RESERVE_USD": "25",
        "GCP_EST_MONTHLY_BASE_USD": "6",
        "GCP_BURST_COST_PER_HR_USD": "0.27",
        "GCP_SPENT_USD": "0",
    }
    vals.update({k: str(v) for k, v in overrides.items()})
    path.write_text("\n".join(f"{k}={v}" for k, v in vals.items()) + "\n")


def test_unconfigured_fails_closed(tmp_path):
    res = MOD.evaluate(str(tmp_path / "missing.env"), str(tmp_path / "log.jsonl"))
    assert res["configured"] is False
    assert res["allow_burst"] is False


def test_active_trial_allows_burst(tmp_path):
    cfg = tmp_path / "gcp.env"
    _write_cfg(cfg)
    res = MOD.evaluate(str(cfg), str(tmp_path / "log.jsonl"), today=dt.date(2027, 1, 8), req_hours=4.0)
    assert res["allow_burst"] is True
    assert res["days_remaining"] == 80
    assert res["remaining_usd"] > 290
    assert res["max_burst_hours"] > 900


def test_expired_trial_denies_burst(tmp_path):
    cfg = tmp_path / "gcp.env"
    _write_cfg(cfg)
    res = MOD.evaluate(str(cfg), str(tmp_path / "log.jsonl"), today=dt.date(2027, 4, 5), req_hours=1.0)
    assert res["allow_burst"] is False
    assert "expired" in res["reason"]


def test_reserve_and_log_burst_deny_when_low(tmp_path):
    cfg = tmp_path / "gcp.env"
    log = tmp_path / "log.jsonl"
    _write_cfg(cfg, GCP_SPENT_USD="270")
    rec = MOD.log_burst(str(cfg), str(log), hours=10.0, rate=0.40, label="sweep")
    assert rec["cost_usd"] == 4.0
    res = MOD.evaluate(str(cfg), str(log), today=dt.date(2027, 1, 5), req_hours=10.0)
    assert res["allow_burst"] is False
    assert "reserve" in res["reason"]
