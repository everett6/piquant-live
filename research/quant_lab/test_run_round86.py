"""PREREG86 harness on synthetic data: the cheat checks catch what they must, and the seed scores exactly 0."""
import numpy as np
import pandas as pd
import pytest

import run_round86 as R86
import sandbox as SB

HEAD = "import numpy as np\nimport pandas as pd\n# EVOLVE-BLOCK-START\n"


def prog(tmp_path, body: str, name: str = "p.py") -> str:
    p = tmp_path / name
    p.write_text(HEAD + body + "\n# EVOLVE-BLOCK-END\n")
    return str(p)


def synth(seed: int = 0) -> dict:
    rng = np.random.default_rng(seed)
    idx = pd.date_range("2019-01-01", "2022-12-31", freq="D", tz="UTC")
    px = {}
    for c in R86.COINS:
        cl = 100 * np.exp(np.cumsum(rng.normal(0.0005, 0.03, len(idx))))
        px[c] = pd.DataFrame({"o": cl, "h": cl * 1.01, "l": cl * 0.99, "c": cl, "v": 1.0}, index=idx)
    days = idx[idx >= "2020-01-01"]
    return {"px": px, "btc": px["BTC"].reindex(days), "eth": px["ETH"].reindex(days),
            "c1_base": pd.Series(0.0002, index=days), "rate": pd.Series(2.0, index=idx), "cuts": list(days[::200][:4])}


def test_code_checks_block_files_calendar_big_numbers_and_imports():
    seed = open(R86.SEED_PROGRAM).read()
    assert SB.code_error(seed) is None
    for body, why in (('def positions(px):\n    return open("x")', "check 1"),
                      ("def positions(px):\n    import os\n    return {}", "check 1"),
                      ("def positions(px):\n    return {c: d.__class__ for c, d in px.items()}", "check 1"),
                      ('def positions(px):\n    return {c: d["c"].index for c, d in px.items()}', "check 2"),
                      ('def positions(px):\n    return {c: (d["c"] > 500) for c, d in px.items()}', "check 2"),
                      ('def positions(px):\n    return {c: np.load("f") for c in px}', "check 1"),
                      ('def positions(px):\n    return {c: np.fromregex("f", "x", float) for c in px}', "check 1"),
                      ('def positions(px):\n    px["BTC"].to_csv("f")\n    return {}', "check 1"),
                      ('def positions(px):\n    np.save("f", 1)\n    return {}', "check 1"),
                      ('def positions(px):\n    px["BTC"]["c"].to_numpy().tofile("f")\n    return {}', "check 1"),
                      ('def positions(px):\n    s = f"{open(1)}"\n    return {}', "check 1")):
        assert SB.code_error(HEAD + body + "\n# EVOLVE-BLOCK-END\n").startswith(why), body
    # names inside strings and comments do not count
    assert SB.code_error(HEAD + 'def positions(px):\n    """open the index"""  # year\n    return {}\n'
                         "# EVOLVE-BLOCK-END\n") is None


@pytest.mark.parametrize("body,why", [
    ('def positions(px):\n    return {c: (d["c"].shift(-1) > d["c"]).astype(float) for c, d in px.items()}', "check 3"),
    ('def positions(px):\n    return {c: d["c"].to_numpy() / 50 for c, d in px.items()}', "check 4"),
    ("def positions(px):\n    raise ValueError('no')", "check 4"),
    ("def positions(px):\n    return {c: np.ones(3) for c in px}", "check 4"),
])
def test_look_ahead_out_of_range_and_broken_programs_score_zero(tmp_path, body, why):
    e = synth()
    with pytest.raises(SB.CheckError, match=why):
        R86.checked_positions(prog(tmp_path, body), e["px"], e["cuts"])


def test_seed_scores_exactly_zero_and_a_causal_rewrite_gets_a_number(tmp_path):
    e = synth()
    e["q42_pos"] = R86.checked_positions(R86.SEED_PROGRAM, e["px"], e["cuts"])
    e["q42_ret"] = R86.book(e, e["q42_pos"])
    assert R86.fitness(R86.SEED_PROGRAM, e) == {"combined_score": 0.0}
    body = ('def positions(px):\n    return {c: (d["c"] > d["c"].rolling(50).mean()).astype(float).to_numpy()'
            " for c, d in px.items()}")
    res = R86.fitness(prog(tmp_path, body), e)
    assert "error" not in res or res["error"].startswith("turnover")
    nan_rule = R86.checked_positions(prog(tmp_path, 'def positions(px):\n    return {c: d["c"].rolling(9).mean() * 0'
                                          " for c, d in px.items()}", "n.py"), e["px"])
    assert all(np.all(p == 0.0) for p in nan_rule.values())  # NaN warm-up becomes flat


def test_fold_gains_are_zero_for_the_same_book():
    r = pd.Series(np.random.default_rng(1).normal(0, 0.01, 1000))
    assert R86.fold_gains(r, r) == [0.0] * 5
