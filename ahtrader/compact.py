"""Merge hourly files older than `hourly_days` into monthly files with daily rows."""
from __future__ import annotations

import gzip
from datetime import datetime, timedelta, timezone

import pandas as pd

from .config import Config
from .store import Store


def compact(cfg: Config, store: Store) -> int:
    cutoff = datetime.now(timezone.utc) - timedelta(days=int(cfg["storage"]["hourly_days"]))
    old = [f for f in store.hourly_files() if store.ts_from_path(f) < cutoff]
    if not old:
        print("Nothing to compact")
        return 0
    df = pd.concat([pd.read_csv(f) for f in old], ignore_index=True)
    df["ts"] = pd.to_datetime(df["ts"], utc=True)
    df["day"] = df["ts"].dt.floor("D")
    df["sold_qty"] = df["sold_qty"].where(df["sold_qty"] >= 0)
    daily = df.groupby(["day", "house", "item_id"]).agg(
        min_unit=("min_unit", "min"), market=("market", "median"), median=("median", "median"),
        qty=("qty", "mean"), auctions=("auctions", "mean"), sold_qty=("sold_qty", "sum"),
        snapshots=("ts", "nunique"),
    ).reset_index()
    daily["qty"] = daily["qty"].round(1)
    daily["auctions"] = daily["auctions"].round(1)
    daily["month"] = daily["day"].dt.strftime("%Y-%m")
    for month, g in daily.groupby("month"):
        p = store.daily_path(month)
        p.parent.mkdir(parents=True, exist_ok=True)
        g = g.drop(columns="month")
        g = g.assign(day=g["day"].dt.strftime("%Y-%m-%d"))
        if p.exists():
            prev = pd.read_csv(p)
            g = pd.concat([prev, g]).drop_duplicates(["day", "house", "item_id"], keep="last")
        with gzip.GzipFile(p, "wb", mtime=0) as f:
            f.write(g.sort_values(["day", "house", "item_id"]).to_csv(index=False).encode())
    for f in old:
        f.unlink()
    # remove empty directories
    for d in sorted((store.root / "hourly").glob("**/"), key=lambda p: -len(p.parts)):
        if d.is_dir() and not any(d.iterdir()):
            d.rmdir()
    print(f"Compacted {len(old)} hourly files into daily rows")
    return len(old)
