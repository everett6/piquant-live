"""PREREG83: score the fixed headline sample with piquant-news-lfm3-v1 on CUDA, once. No return column is read
(only PREREG4 L1's own sampler, to rebuild and exclude its 4,000). Writes ~/piquant-collect/train/prereg83_scores.parquet.

  "/home/everett/Gemma 4 12B Distill/.venv/bin/python" -I score_prereg83.py
"""
import argparse
import glob
import hashlib
import os
import sys
import time

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import build_labels as BL  # noqa: E402
import eval_l1 as L1  # noqa: E402

START, END = pd.Timestamp("2024-07-01", tz="UTC"), pd.Timestamp("2025-07-01", tz="UTC")
SOURCES, BATCH = ("cryptonewsimpact", "coindesk"), 64


def headline_id(title_key: str) -> str:
    return hashlib.sha1(title_key.encode()).hexdigest()[:20]


def pool(lab: pd.DataFrame, teacher_ids: set, l1_ids: set) -> pd.DataFrame:
    p = lab[(lab["split"] == "val") & lab["source"].isin(SOURCES) & (lab["ts"] >= START) & (lab["ts"] < END)].copy()
    p["id"] = [headline_id(k) for k in p["title_key"]]
    p = p[~p["id"].isin(teacher_ids | l1_ids)].drop_duplicates("title_key")
    return p.sort_values("ts").reset_index(drop=True)


def num(pred, key: str, lo: float, hi: float) -> float:
    v = pred.get(key) if isinstance(pred, dict) else None
    return float(np.clip(v, lo, hi)) if isinstance(v, (int, float)) and not isinstance(v, bool) else np.nan


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default=os.path.expanduser("~/piquant-collect"))
    ap.add_argument("--model", default=os.path.expanduser("~/models/piquant-news-lfm3-v1/merged"))
    a = ap.parse_args()
    out = os.path.join(a.dir, "train", "prereg83_scores.parquet")
    if os.path.exists(out):
        raise SystemExit(f"{out} exists: PREREG83 scores once")
    t0 = time.time()
    lab = pd.read_parquet(os.path.join(a.dir, "train", "labels.parquet"),
                          columns=["source", "title", "ts", "title_key", "split"])
    teacher_ids = set()
    for p in sorted(glob.glob(os.path.join(a.dir, "teacher", "*.jsonl.gz"))):
        teacher_ids |= {r.get("id") for r in BL.read_jsonl_gz([p])}
    l1_ids = set(L1.sample_rows(a.dir)["id"])
    assert len(l1_ids) == L1.N_SAMPLE, len(l1_ids)
    s = pool(lab, teacher_ids, l1_ids)
    assert s["ts"].max() < END
    print(f"sample={len(s)} days={s['ts'].dt.floor('D').nunique()} (L1 excluded {len(l1_ids)})", flush=True)

    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer
    import train_lfm3 as TL
    tok = AutoTokenizer.from_pretrained(a.model, trust_remote_code=True)
    model = AutoModelForCausalLM.from_pretrained(a.model, dtype=torch.bfloat16, trust_remote_code=True,
                                                 device_map="cuda")
    pred = []
    for i in range(0, len(s), 2048):  # progress lines only; batches inside predict stay BATCH
        pred += TL.predict(model, tok, s["title"].iloc[i:i + 2048].tolist(), batch=BATCH)
        print(f"{len(pred)}/{len(s)} {time.time() - t0:.0f}s", flush=True)
    s["direction"] = [num(p, "direction", -1, 1) for p in pred]
    s["magnitude"] = [num(p, "magnitude", 0, 1) for p in pred]
    s[["id", "ts", "source", "direction", "magnitude"]].to_parquet(out, index=False)
    print(f"wrote {out}: valid {float((s['direction'].notna() & s['magnitude'].notna()).mean()):.4f}, "
          f"{time.time() - t0:.0f}s", flush=True)


if __name__ == "__main__":
    main()
