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
