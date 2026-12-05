"""On-disk data layout (the `data` git branch is checked out as the store).

store/
  meta.json                     realm/house ids, last snapshot info
  items.csv                     item catalogue incl. vendor sell price
  hourly/YYYY/MM/DD/HH.csv.gz   aggregated snapshot, one file per hour (never rewritten)
  daily/YYYY-MM.csv.gz          compacted daily aggregates of older data
  latest/snipes.json            vendor snipes from the most recent snapshot
"""
from __future__ import annotations

import gzip
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

HOURLY_COLUMNS = [
    "ts", "house", "item_id", "min_unit", "market", "median",
    "qty", "qty_near_min", "auctions", "sold_qty",
]
ITEM_COLUMNS = [
    "item_id", "name", "quality", "item_class", "item_subclass",
    "sell_price", "purchase_price", "status",
]


class Store:
    def __init__(self, root: str | Path):
        self.root = Path(root)

    # ---------- meta ----------
    @property
    def meta_path(self) -> Path:
        return self.root / "meta.json"

    def load_meta(self) -> dict:
        if self.meta_path.exists():
            return json.loads(self.meta_path.read_text(encoding="utf-8"))
        return {}

    def save_meta(self, meta: dict) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        self.meta_path.write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")

    # ---------- items ----------
    @property
    def items_path(self) -> Path:
        return self.root / "items.csv"

    def load_items(self) -> pd.DataFrame:
        if self.items_path.exists():
            df = pd.read_csv(self.items_path, dtype={"name": str, "item_class": str, "item_subclass": str,
                                                     "quality": str, "status": str})
            return df.set_index("item_id")
        return pd.DataFrame(columns=ITEM_COLUMNS).set_index("item_id")

    def save_items(self, df: pd.DataFrame) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        df.sort_index().reset_index()[ITEM_COLUMNS].to_csv(self.items_path, index=False)

    # ---------- hourly ----------
    def hourly_path(self, ts: datetime) -> Path:
        return self.root / "hourly" / f"{ts:%Y}" / f"{ts:%m}" / f"{ts:%d}" / f"{ts:%H}.csv.gz"

    def write_hourly(self, ts: datetime, rows: pd.DataFrame) -> Path:
        p = self.hourly_path(ts)
        p.parent.mkdir(parents=True, exist_ok=True)
        rows = rows[HOURLY_COLUMNS]
        # mtime=0 keeps the gzip bytes deterministic
        with gzip.GzipFile(p, "wb", mtime=0) as f:
            f.write(rows.to_csv(index=False).encode("utf-8"))
        return p

    def merge_hourly(self, ts: datetime, rows: pd.DataFrame) -> Path:
        """Write rows into the hour file, replacing only the houses present in `rows`."""
        p = self.hourly_path(ts)
        if p.exists():
            old = pd.read_csv(p)
            old = old[~old["house"].isin(rows["house"].unique())]
            rows = pd.concat([old, rows], ignore_index=True)
        return self.write_hourly(ts, rows)

    def houses_on_day(self, day: datetime, skip_hour: int | None = None) -> set[str]:
        d = self.hourly_path(day).parent
        out: set[str] = set()
        if not d.exists():
            return out
        for f in d.glob("*.csv.gz"):
            if skip_hour is not None and f.name.startswith(f"{skip_hour:02d}."):
                continue
            out |= set(pd.read_csv(f, usecols=["house"])["house"].unique())
        return out

    def hourly_files(self, since: datetime | None = None) -> list[Path]:
        base = self.root / "hourly"
        if not base.exists():
            return []
        files = sorted(base.glob("*/*/*/*.csv.gz"))
        if since is None:
            return files
        out = []
        for f in files:
            ts = self.ts_from_path(f)
            if ts >= since.replace(minute=0, second=0, microsecond=0):
                out.append(f)
        return out

    @staticmethod
    def ts_from_path(p: Path) -> datetime:
        y, m, d = p.parent.parent.parent.name, p.parent.parent.name, p.parent.name
        h = p.name.split(".")[0]
        return datetime(int(y), int(m), int(d), int(h), tzinfo=timezone.utc)

    def load_hourly(self, days: float, item_ids: set[int] | None = None) -> pd.DataFrame:
        since = datetime.now(timezone.utc) - timedelta(days=days)
        files = self.hourly_files(since)
        # if data is stale (collector stopped), still show the last `days` of what we have
        if not files:
            all_files = self.hourly_files()
            if all_files:
                last = self.ts_from_path(all_files[-1])
                files = self.hourly_files(last - timedelta(days=days))
        if not files:
            return pd.DataFrame(columns=HOURLY_COLUMNS)
        frames = []
        for f in files:
            part = pd.read_csv(f)
            if item_ids is not None:
                part = part[part["item_id"].isin(item_ids)]
            frames.append(part)
        df = pd.concat(frames, ignore_index=True)
        df["ts"] = pd.to_datetime(df["ts"], utc=True)
        for c in ("min_unit", "market", "median"):
            df[c] = df[c].astype("float64")
        for c in ("qty", "qty_near_min", "auctions", "sold_qty"):
            df[c] = df[c].fillna(0).astype("int64")
        df["item_id"] = df["item_id"].astype("int64")
        return df

    # ---------- daily ----------
    def daily_path(self, month: str) -> Path:
        return self.root / "daily" / f"{month}.csv.gz"

    def load_daily(self) -> pd.DataFrame:
        base = self.root / "daily"
        files = sorted(base.glob("*.csv.gz")) if base.exists() else []
        if not files:
            return pd.DataFrame()
        df = pd.concat([pd.read_csv(f) for f in files], ignore_index=True)
        df["day"] = pd.to_datetime(df["day"], utc=True)
        return df

    # ---------- latest ----------
    def save_latest(self, name: str, obj) -> None:
        p = self.root / "latest" / f"{name}.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")

    def load_latest(self, name: str, default=None):
        p = self.root / "latest" / f"{name}.json"
        if p.exists():
            return json.loads(p.read_text(encoding="utf-8"))
        return default


def save_state(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, "wt", encoding="utf-8") as f:
        json.dump(state, f)


def load_state(path: Path) -> dict | None:
    if not path.exists():
        return None
    try:
        with gzip.open(path, "rt", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None
