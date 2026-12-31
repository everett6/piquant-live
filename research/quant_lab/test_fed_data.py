"""fed_data: FRED parsing, causal Fed inputs, rate decisions, and a nightly refresh that never stops the service."""
import numpy as np
import pandas as pd
import pytest

import fed_data as F
import multimodal_features as MF

DAY = pd.Timedelta(days=1)


def utc(s: str) -> pd.Timestamp:
    return pd.Timestamp(s, tz="UTC")


def test_parse_drops_holidays_and_reads_utc_days():
    s = F.parse_fred_csv("observation_date,DGS2\n2024-01-02,4.33\n2024-01-03,.\n2024-01-04,4.38\n")
    assert list(s) == [4.33, 4.38] and s.index[1] == utc("2024-01-04")


@pytest.mark.parametrize("text", ["<html>busy</html>", "a,b,c\n1,2,3\n", "observation_date,DGS2\n"])
def test_parse_rejects_what_is_not_a_series(text):
    with pytest.raises(ValueError):
        F.parse_fred_csv(text)


def test_fed_inputs_use_only_what_was_public_at_the_close():
    days = pd.date_range("2024-01-01", "2024-06-30", freq="D", tz="UTC")
    biz = days[days.dayofweek < 5]
    y2 = pd.Series(4 + np.random.default_rng(0).normal(0, 0.05, len(biz)).cumsum(), index=biz)
    upper = pd.Series(5.5, index=pd.date_range("2023-10-01", "2024-06-30", freq="D", tz="UTC"))
    upper[upper.index >= utc("2024-04-01")] = 5.25  # cut announced 03-31, in effect 04-01
    base = F.fed_features(y2, upper, days)
    t, col = utc("2024-05-15"), "ust2y_chg_21d"
    bumped = y2.copy()
    bumped[t] += 1.0
    after = F.fed_features(bumped, upper, days)
    assert after.loc[:t, col].equals(base.loc[:t, col])  # day t's yield is posted after close t
    assert after.loc[t + DAY, col] == pytest.approx(base.loc[t + DAY, col] + 1.0)
    y = y2.reindex(days).ffill()
    assert base.loc[utc("2024-05-20"), col] == pytest.approx(y[utc("2024-05-19")] - y[utc("2024-04-28")])  # weekend carry
    rate = base["fed_rate_chg_91d"]
    assert rate[utc("2024-03-31")] == 0 and rate[utc("2024-04-01")] == pytest.approx(-0.25)


def test_rate_decisions_date_each_change_on_its_announcement_day():
    upper = pd.Series([2.5, 2.5, 2.25, 2.25], index=pd.date_range("2019-07-30", periods=4, freq="D", tz="UTC"))
    d = F.rate_decisions(upper)
    assert list(d["announced"]) == [utc("2019-07-31")] and list(d["change_bp"]) == [-25]


def test_refresh_keeps_yesterdays_file_when_fred_is_down(tmp_path, monkeypatch):
    path = tmp_path / "fed_1D.csv"
    path.write_text("old")

    def down(*_a, **_k):
        raise OSError("timed out")

    monkeypatch.setattr(F, "fetch_fred", down)
    assert F.refresh(str(path)).startswith("kept old file") and path.read_text() == "old"


def test_refresh_writes_both_series_and_the_loader_adds_the_fed_inputs(tmp_path, monkeypatch):
    days = pd.date_range("2024-01-01", "2024-03-31", freq="D", tz="UTC")
    fake = {"DGS2": pd.Series(np.linspace(4.0, 4.6, len(days)), index=days), "DFEDTARU": pd.Series(5.5, index=days)}
    monkeypatch.setattr(F, "fetch_fred", lambda sid, **_k: fake[sid])
    assert F.refresh(str(tmp_path / "fed_1D.csv")).startswith("ok")
    mm = tmp_path / "multimodal_1D.csv"
    pd.DataFrame({"btc_vrp": 0.1}, index=days).to_csv(mm)
    out = MF.load_multimodal_csv(str(mm))
    assert out.loc[utc("2024-03-31"), "ust2y_chg_21d"] == pytest.approx(21 * 0.6 / 90)
    assert pd.isna(out.loc[utc("2024-03-31"), "fed_rate_chg_91d"])  # 90 days of history: none 91 days back
    assert out["btc_vrp"].eq(0.1).all()


def test_dtb3_refresh_appends_new_days_and_keeps_the_old_file_on_a_failed_fetch(tmp_path, monkeypatch):
    path = tmp_path / "DTB3.csv"
    path.write_text("date,rate\n2026-11-09,4.10\n2026-11-10,4.12\n")
    days = pd.DatetimeIndex(["2026-11-10", "2026-11-12", "2026-11-13"], tz="UTC")
    monkeypatch.setattr(F, "fetch_fred", lambda sid, **_k: pd.Series([9.99, 4.05, 4.0], index=days))
    assert F.refresh_dtb3(str(path)) == "ok (+2, last 2026-11-13)"
    df = pd.read_csv(path)
    assert df["date"].tolist() == ["2026-11-09", "2026-11-10", "2026-11-12", "2026-11-13"]
    assert df["rate"].tolist() == [4.10, 4.12, 4.05, 4.0]

    def down(*_a, **_k):
        raise OSError("timed out")

    before = path.read_text()
    monkeypatch.setattr(F, "fetch_fred", down)
    assert F.refresh_dtb3(str(path)).startswith("kept old file") and path.read_text() == before


def test_dtb3_refresh_seeds_a_missing_or_empty_file(tmp_path, monkeypatch):
    path = tmp_path / "macro" / "DTB3.csv"
    days = pd.DatetimeIndex(["2026-11-12", "2026-11-13"], tz="UTC")
    starts = []

    def fake(sid, start=None, **_k):
        starts.append((sid, start))
        return pd.Series([4.0, 4.05], index=days, name="DTB3")

    monkeypatch.setattr(F, "fetch_fred", fake)
    assert F.refresh_dtb3(str(path)) == "ok (+2, last 2026-11-13)"
    assert starts == [("DTB3", "2014-01-01")]
    df = pd.read_csv(path)
    assert df["date"].tolist() == ["2026-11-12", "2026-11-13"] and df["rate"].tolist() == [4.0, 4.05]

    path.write_text("")
    monkeypatch.setattr(F, "fetch_fred", lambda sid, **_k: pd.Series([4.1], index=pd.DatetimeIndex(["2026-11-14"], tz="UTC")))
    assert F.refresh_dtb3(str(path)) == "ok (+1, last 2026-11-14)"
