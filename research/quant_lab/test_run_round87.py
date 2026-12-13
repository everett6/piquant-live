"""PREREG87 on synthetic data: features reach the rule and are cut by the causality check, the seed scores 0, and
the paper ledger records each day once, only from its start, and gives one verdict."""
import numpy as np
import pandas as pd
import pytest

import paper87 as P
import run_round86 as R86
import run_round87 as R87
from run_round86 import SB

HEAD = "import numpy as np\nimport pandas as pd\n# EVOLVE-BLOCK-START\n"


def prog(tmp_path, body: str, name: str = "p.py") -> str:
    p = tmp_path / name
    p.write_text(HEAD + body + "\n# EVOLVE-BLOCK-END\n")
    return str(p)


def synth(end: str = "2022-12-31", seed: int = 0) -> dict:
    rng = np.random.default_rng(seed)
    idx = pd.date_range("2019-01-01", end, freq="D", tz="UTC")
    px = {}
    for c in ("BTC", "ETH"):
        cl = 100 * np.exp(np.cumsum(rng.normal(0.0005, 0.03, len(idx))))
        px[c] = pd.DataFrame({"o": cl, "h": cl * 1.01, "l": cl * 0.99, "c": cl, "v": 1.0}, index=idx)
    f = pd.DataFrame({"btc_vol_z20": rng.normal(size=len(idx)), "btc_ret5": rng.normal(size=len(idx))}, index=idx)
    days = idx[idx >= P.BOOK_START]
    return {"px": px, "f": f, "rate": pd.Series(2.0, index=idx), "cuts": list(days[::200][:4])}


def test_seed_scores_zero_features_work_and_a_future_feature_row_is_caught(tmp_path):
    e = synth()
    e["seed_pos"] = R86.checked_positions(P.SEED_PROGRAM, e["px"], e["cuts"], e["f"])
    e["seed_ret"] = P.sleeve(e["px"], e["seed_pos"], e["rate"])
    assert R87.fitness(P.SEED_PROGRAM, e) == {"combined_score": 0.0}
    calm = 'def positions(px, f):\n    w = (f["btc_vol_z20"].to_numpy() < 1).astype(float)\n    return {c: w for c in px}'
    res = R87.fitness(prog(tmp_path, calm), e)
    assert "error" not in res or res["error"].startswith("turnover")
    peek = 'def positions(px, f):\n    w = (f["btc_ret5"].shift(-1) > 0).astype(float).to_numpy()\n    return {c: w for c in px}'
    with pytest.raises(SB.CheckError, match="check 3"):
        R86.checked_positions(prog(tmp_path, peek, "q.py"), e["px"], e["cuts"], e["f"])


def test_flat_rule_is_scored_on_the_difference_not_on_its_own_calm():
    a = pd.Series(np.random.default_rng(2).normal(0.004, 0.01, 1500))  # makes money in every block
    flat = pd.Series(0.0001, index=a.index)  # cash only: its own Sharpe would be huge
    assert np.median(R87.diff_folds(flat, a)) < 0  # the seed made money, so being out lost
    assert R87.diff_folds(a, a) == [0.0] * 5


def test_paper_ledger_records_from_start_once_and_gives_one_verdict(tmp_path, monkeypatch):
    e = synth("2021-12-31")
    monkeypatch.setattr(P, "BEST_PROGRAM", prog(tmp_path, "def positions(px, f):\n    return {c: np.ones(len(d)) * 0.5"
                                                          " for c, d in px.items()}"))
    led = {"start": "2021-06-01", "days": {}}
    led = P.record(led, e["px"], e["f"], e["rate"], pd.Timestamp("2021-07-01", tz="UTC"))
    assert min(led["days"]) == "2021-06-01" and max(led["days"]) == "2021-06-30" and len(led["days"]) == 30
    frozen = dict(led["days"])
    led["days"]["2021-06-01"]["candidate"] = 9.9  # a recorded day is never recomputed
    led = P.record(led, e["px"], e["f"], e["rate"], pd.Timestamp("2021-12-31", tz="UTC"))
    assert led["days"]["2021-06-01"]["candidate"] == 9.9 and set(frozen) < set(led["days"])
    assert led["active_days"] >= 90 and led["verdict"]["result"] in ("PASS", "FAIL")
    first = led["verdict"]
    led = P.record(led, e["px"], e["f"], e["rate"], pd.Timestamp("2021-12-31", tz="UTC"))
    assert led["verdict"] == first


def test_a_day_eth_has_not_arrived_for_is_left_for_the_next_night(tmp_path, monkeypatch):
    px = synth(end="2020-06-30")["px"]
    px["ETH"] = px["ETH"].iloc[:-1]  # ETH's download for the last day failed
    monkeypatch.setattr(P.AD, "_load_daily_candles", lambda product, lab_mod, until=None, **k: px[product[:3]])
    got, f = P.inputs(pd.Timestamp("2020-07-01", tz="UTC"), csv_dir=str(tmp_path))
    assert got["BTC"].index[-1] == got["ETH"].index[-1] == px["ETH"].index[-1] == f.index[-1]
    assert got["ETH"]["c"].iloc[-1] == px["ETH"]["c"].iloc[-1]  # a real close, not a copy of the day before


def test_ledger_refuses_to_record_after_a_program_file_changes(tmp_path, monkeypatch):
    best, seed = tmp_path / "best.py", tmp_path / "seed.py"
    best.write_text("a"), seed.write_text("b")
    monkeypatch.setattr(P, "BEST_PROGRAM", str(best)), monkeypatch.setattr(P, "SEED_PROGRAM", str(seed))
    monkeypatch.setattr(P, "LEDGER", str(tmp_path / "led.json"))
    monkeypatch.setattr(P, "inputs", lambda today: ({}, None)), monkeypatch.setattr(P, "rate", lambda: None)
    monkeypatch.setattr(P, "record", lambda led, *a: {**led, "active_days": 0})
    P.main()  # first night stores the fingerprints
    best.write_text("a changed program")
    with pytest.raises(SystemExit):
        P.main()
