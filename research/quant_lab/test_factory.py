import datetime as dt

import factory as F


def at(day: str, hhmm: str) -> dt.datetime:
    return dt.datetime.fromisoformat(f"{day}T{hhmm}:00+00:00")


def test_plan_runs_daily_steps_once_after_the_close_then_spends_the_budget():
    st: dict = {}
    assert F.plan(at("2026-12-10", "00:10"), st, 1000, 100) == "discover"  # day's candle not final yet
    assert st == {"budget_day": "2026-12-10", "trials_at_day_start": 1000}
    assert F.plan(at("2026-12-10", "00:40"), st, 1006, 100) == "daily"
    st["daily_done"] = "2026-12-10"
    assert F.plan(at("2026-12-10", "05:00"), st, 1099, 100) == "discover"
    assert F.plan(at("2026-12-10", "06:00"), st, 1100, 100) == "wait"  # 100 charged today
    assert F.plan(at("2026-12-11", "00:01"), st, 1104, 100) == "discover"  # new day, new budget
    assert st["trials_at_day_start"] == 1104
    assert F.plan(at("2026-12-11", "00:35"), st, 1110, 100) == "daily"


def test_openrouter_sits_out_until_the_next_utc_day_after_a_429():
    st: dict = {}
    assert [F.pick_mode(r, st, "2026-12-10") for r in range(3)] == ["llamacpp", "openrouter", "symbolic"]
    st["openrouter_off_until"] = "2026-12-11"
    assert [F.pick_mode(r, st, "2026-12-10") for r in range(4)] == ["llamacpp", "symbolic"] * 2
    assert F.pick_mode(1, st, "2026-12-11") == "openrouter"


def test_overdue_flags_long_failures_only():
    st: dict = {}
    assert F.overdue(at("2026-12-10", "01:00"), st) == [] and st["last_ok_round"].startswith("2026-12-10T01:00")
    st["daily_fail_since"] = at("2026-12-10", "00:35").isoformat()
    assert F.overdue(at("2026-12-10", "03:30"), st) == []
    assert [k for k, _ in F.overdue(at("2026-12-11", "01:01"), st)] == ["daily", "discover"]


def test_alert_env_parsing_matches_the_go_engine(tmp_path):
    p = tmp_path / "alert.env"
    p.write_text('# owner alerts\nexport PIQUANT_SMTP_USER="me@example.com"\nPIQUANT_SMTP_PASS=abcd efgh ijkl mnop\n')
    c = F.load_alert_env(str(p))
    assert c["PIQUANT_SMTP_USER"] == "me@example.com" and c["PIQUANT_SMTP_PASS"] == "abcdefghijklmnop"
    assert c["PIQUANT_ALERT_TO"] == "me@example.com" and c["PIQUANT_SMTP_ADDR"] == "smtp.gmail.com:587"
    assert F.load_alert_env(str(tmp_path / "missing.env"))["PIQUANT_SMTP_PASS"] == ""


def test_alert_emails_once_per_key_per_12h_and_is_log_only_without_config(tmp_path, monkeypatch, capsys):
    sent = []

    class FakeSMTP:
        def __init__(self, host, port, timeout):
            sent.append((host, port, timeout))

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def starttls(self):
            sent.append("tls")

        def login(self, user, pw):
            pass

        def send_message(self, msg):
            sent.append(msg["Subject"])

    monkeypatch.setattr(F.smtplib, "SMTP", FakeSMTP)
    env = tmp_path / "alert.env"
    env.write_text("PIQUANT_SMTP_USER=me@example.com\nPIQUANT_SMTP_PASS=x\n")
    st: dict = {}
    F.send_alert("daily", "nightly steps failing", "body", st, at("2026-12-10", "04:00"), str(env))
    F.send_alert("daily", "nightly steps failing", "body", st, at("2026-12-10", "15:59"), str(env))
    assert sent == [("smtp.gmail.com", 587, 30), "tls", "[PiQuant factory] nightly steps failing"]
    F.send_alert("daily", "nightly steps failing", "body", st, at("2026-12-10", "16:01"), str(env))
    assert len(sent) == 6
    F.send_alert("other", "x", "body", st, at("2026-12-10", "16:01"), str(tmp_path / "missing.env"))
    assert len(sent) == 6 and "not set up" in capsys.readouterr().out


def test_weekly_body_counts_the_last_7_days():
    shadow = {"count": 2, "health_counts": {"WARMUP": 1, "HEALTHY": 1}, "candidates": [
        {"expr": "a", "live_sharpe": 0.4, "health": "WARMUP"}, {"expr": "b", "live_sharpe": 1.2, "health": "HEALTHY"}]}
    log = [{"timestamp_utc": "2026-11-01T00:00:00+00:00", "cv_summary": {"x": 1}},
           {"timestamp_utc": "2026-12-08T00:00:00+00:00", "cv_summary": {"x": 1}, "accepted": True},
           {"timestamp_utc": "2026-12-09T00:00:00+00:00", "reject_reason": "NOVELTY_GATE: corr 0.99"},
           {"timestamp_utc": "2026-12-10T00:00:00+00:00", "reject_reason": "TREND_TWIN_GATE: signal corr 0.81"}]
    body = F.weekly_body(shadow, log, at("2026-12-14", "01:00"))
    assert body.index("| b") < body.index("| a")
    assert "3 ideas checked, 1 accepted, 1 dropped as near-copies, 1 as trend copies, 0 repeats skipped, 1 trials charged" in body


def test_rate_limit_exit_code_matches_auto_discover():
    import auto_discover as AD
    assert F.RATE_LIMITED == AD.OPENROUTER_RATE_LIMITED
