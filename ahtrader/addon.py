"""Plan B data source: import prices from Auctionator's SavedVariables.

Runs on the gaming PC. After an Auctionator full scan + /reload (or logout) the file
WTF/Account/<account>/SavedVariables/Auctionator.lua is rewritten; the watcher imports it
into the `data` branch checkout (./store) and pushes it to GitHub.

Auctionator price database layout (AUCTIONATOR_PRICE_DATABASE):
  { "__dbversion" = N,
    "<Realm> <Faction>" = {            # one table per auction house
        "<itemKey>" = { m = latest min buyout (copper),
                        h = {[day] = highest min of that day},
                        l = {[day] = lowest min of that day},
                        a = {[day] = available quantity} } } }
Day numbers count days since 2020-01-01 (local time); we verify that against the file time.
"""
from __future__ import annotations

import glob
import hashlib
import json
import os
import re
import subprocess
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

from .collect import classify_house
from .lua import load_saved_variables
from .store import HOURLY_COLUMNS, Store

DB_VAR = "AUCTIONATOR_PRICE_DATABASE"
DAY0 = date(2020, 1, 1)
BACKFILL_HOUR_LOCAL = 12
SEARCH_GLOBS = [
    "{drive}:/Program Files (x86)/World of Warcraft/*/WTF/Account/*/SavedVariables/Auctionator.lua",
    "{drive}:/Program Files/World of Warcraft/*/WTF/Account/*/SavedVariables/Auctionator.lua",
    "{drive}:/World of Warcraft/*/WTF/Account/*/SavedVariables/Auctionator.lua",
    "{drive}:/Games/World of Warcraft/*/WTF/Account/*/SavedVariables/Auctionator.lua",
    "{drive}:/Hry/World of Warcraft/*/WTF/Account/*/SavedVariables/Auctionator.lua",
    "{drive}:/Battle.net/World of Warcraft/*/WTF/Account/*/SavedVariables/Auctionator.lua",
]


# ---------------------------------------------------------------- locating the file

def find_files(wow_path: str = "") -> list[Path]:
    """All Auctionator.lua files, newest first."""
    hits: list[str] = []
    if wow_path:
        base = Path(wow_path)
        if base.is_file():
            return [base]
        hits += glob.glob(str(base / "WTF/Account/*/SavedVariables/Auctionator.lua"))
        hits += glob.glob(str(base / "*/WTF/Account/*/SavedVariables/Auctionator.lua"))
    else:
        for drive in "CDEFG":
            if not os.path.exists(f"{drive}:/"):
                continue
            for g in SEARCH_GLOBS:
                hits += glob.glob(g.format(drive=drive))
    files = sorted({Path(h) for h in hits}, key=lambda p: p.stat().st_mtime, reverse=True)
    return files


def load_db(path: Path) -> dict:
    text = path.read_text(encoding="utf-8", errors="replace")
    # parse only the price database assignment (the file may hold other big tables)
    m = re.search(rf"^{DB_VAR}\s*=", text, re.M)
    if not m:
        raise ValueError(f"{DB_VAR} not found in {path} – is this Auctionator's file?")
    nxt = re.search(r"^[A-Za-z_][A-Za-z0-9_]*\s*=", text[m.end():], re.M)
    chunk = text[m.start(): m.end() + nxt.start()] if nxt else text[m.start():]
    return load_saved_variables(chunk)[DB_VAR]


# ---------------------------------------------------------------- conversion

def item_id(key) -> int | None:
    if isinstance(key, int):
        return key
    s = str(key)
    if s.isdigit():
        return int(s)
    m = re.match(r"^(?:g|gr|i|item)?:?(\d+)(?::|$)", s)
    return int(m.group(1)) if m else None


def _days(entry: dict, field: str) -> dict[int, float]:
    v = entry.get(field)
    if not isinstance(v, dict):
        return {}
    out = {}
    for k, x in v.items():
        try:
            out[int(k)] = float(x)
        except (TypeError, ValueError):
            continue
    return out


def day_offset(db: dict, file_date: date) -> int:
    """Value to add to an Auctionator day number to get days since DAY0.

    Normally 0. If the newest day in the file does not match the file's date (different
    epoch in this Auctionator version), align the newest day with the file date.
    """
    newest = None
    for realm, items in db.items():
        if not isinstance(items, dict) or str(realm).startswith("__"):
            continue
        for entry in items.values():
            if isinstance(entry, dict):
                for f in ("l", "h", "a"):
                    d = _days(entry, f)
                    if d:
                        mx = max(d)
                        newest = mx if newest is None or mx > newest else newest
    if newest is None:
        return 0
    expected = (file_date - DAY0).days
    return 0 if abs(expected - newest) <= 1 else expected - newest


def realm_houses(db: dict) -> dict[str, str]:
    out = {}
    for realm in db:
        if str(realm).startswith("__") or not isinstance(db[realm], dict):
            continue
        house = classify_house(str(realm))
        if house:
            out[realm] = house
    return out


def convert(db: dict, file_mtime: float) -> tuple[dict[str, pd.DataFrame], dict[str, pd.DataFrame]]:
    """Returns ({house: today's snapshot rows}, {house: history rows (one per item and past day)})."""
    local_dt = datetime.fromtimestamp(file_mtime).astimezone()
    today = local_dt.date()
    offset = day_offset(db, today)
    today_n = (today - DAY0).days
    snap: dict[str, pd.DataFrame] = {}
    hist: dict[str, pd.DataFrame] = {}
    for realm, house in realm_houses(db).items():
        s_rows, h_rows = [], []
        for key, entry in db[realm].items():
            iid = item_id(key)
            if iid is None or not isinstance(entry, dict):
                continue
            lo, hi, av = _days(entry, "l"), _days(entry, "h"), _days(entry, "a")
            days = set(lo) | set(hi)
            for d in days:
                dn = d + offset
                low = lo.get(d, hi.get(d))
                high = hi.get(d, low)
                if not low or low <= 0:
                    continue
                qty = int(av.get(d, 0) or 0)
                if dn == today_n:
                    m = entry.get("m")
                    cur = float(m) if isinstance(m, (int, float)) and m > 0 else low
                    s_rows.append({"item_id": iid, "min_unit": cur, "market": cur, "median": (low + high) / 2,
                                   "qty": qty, "qty_near_min": qty, "auctions": 0, "sold_qty": -1})
                elif dn < today_n:
                    h_rows.append({"day": dn, "item_id": iid, "min_unit": low, "market": (low + high) / 2,
                                   "median": (low + high) / 2, "qty": qty, "qty_near_min": qty,
                                   "auctions": 0, "sold_qty": -1})
        if s_rows:
            snap[house] = pd.DataFrame(s_rows).drop_duplicates("item_id", keep="last")
        if h_rows:
            hist[house] = pd.DataFrame(h_rows).drop_duplicates(["day", "item_id"], keep="last")
    return snap, hist


def _signature(df: pd.DataFrame) -> str:
    return hashlib.sha1(df.sort_values("item_id").to_csv(index=False).encode()).hexdigest()


def import_file(path: Path, store: Store, state: dict, backfill: bool = True) -> list[str]:
    """Import one Auctionator.lua into the store. Returns a list of change descriptions."""
    mtime = path.stat().st_mtime
    db = load_db(path)
    snap, hist = convert(db, mtime)
    changes = []
    sigs = state.setdefault("signatures", {})
    hour = datetime.fromtimestamp(mtime, tz=timezone.utc).replace(minute=0, second=0, microsecond=0)
    for house, rows in snap.items():
        sig = _signature(rows)
        if sigs.get(house) == sig:
            continue
        out = rows.copy()
        out.insert(0, "house", house)
        out.insert(0, "ts", hour.isoformat())
        store.merge_hourly(hour, out[HOURLY_COLUMNS])
        sigs[house] = sig
        changes.append(f"{house}: {len(rows)} items @ {hour:%Y-%m-%d %H}:00 UTC")
    if backfill:
        for house, rows in hist.items():
            added = 0
            for dn, g in rows.groupby("day"):
                local_noon = datetime.combine(DAY0 + timedelta(days=int(dn)), datetime.min.time()) \
                    .replace(hour=BACKFILL_HOUR_LOCAL).astimezone()
                ts = local_noon.astimezone(timezone.utc).replace(minute=0, second=0, microsecond=0)
                if house in store.houses_on_day(ts, skip_hour=ts.hour):
                    continue  # a real scan exists that day
                p = store.hourly_path(ts)
                if p.exists() and house in set(pd.read_csv(p, usecols=["house"])["house"]):
                    continue  # already backfilled
                out = g.drop(columns="day").copy()
                out.insert(0, "house", house)
                out.insert(0, "ts", ts.isoformat())
                store.merge_hourly(ts, out[HOURLY_COLUMNS])
                added += 1
            if added:
                changes.append(f"{house}: history backfilled for {added} days")
    if changes:
        meta = store.load_meta()
        meta["source"] = "auctionator"
        meta["last_snapshot"] = hour.isoformat()
        meta["realm_names"] = sorted({str(r) for r in realm_houses(db)})
        store.save_meta(meta)
    return changes


def inspect(path: Path) -> str:
    db = load_db(path)
    lines = [f"file: {path}", f"modified: {datetime.fromtimestamp(path.stat().st_mtime)}",
             f"__dbversion: {db.get('__dbversion')}", "", "auction houses:"]
    for realm, items in db.items():
        if not isinstance(items, dict):
            continue
        lines.append(f"  {realm!r} -> {classify_house(str(realm))}  ({len(items)} items)")
    houses = realm_houses(db)
    if houses:
        realm = next(iter(houses))
        sample = list(db[realm].items())[:3]
        lines += ["", "sample entries:"] + [f"  {k!r}: {json.dumps(v, default=str)[:300]}" for k, v in sample]
    off = day_offset(db, datetime.fromtimestamp(path.stat().st_mtime).date())
    lines.append(f"\nday offset vs 2020-01-01 epoch: {off} (0 = as expected)")
    snap, hist = convert(db, path.stat().st_mtime)
    for h in snap:
        lines.append(f"today {h}: {len(snap[h])} items")
    for h in hist:
        lines.append(f"history {h}: {hist[h]['day'].nunique()} days, {len(hist[h])} rows")
    return "\n".join(lines)


# ---------------------------------------------------------------- git + watch loop

def _git(*args, cwd: Path, check=True) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=cwd, check=check, capture_output=True, text=True)


def ensure_store(store_dir: Path, repo_dir: Path) -> None:
    if (store_dir / ".git").exists():
        return
    url = _git("remote", "get-url", "origin", cwd=repo_dir).stdout.strip()
    print(f"Cloning data branch from {url} into {store_dir} ...")
    subprocess.run(["git", "clone", "--depth", "1", "-b", "data", url, str(store_dir)], check=True)


def sync_store(store_dir: Path) -> None:
    _git("fetch", "--depth", "1", "origin", "data", cwd=store_dir)
    _git("reset", "--hard", "origin/data", cwd=store_dir)
    _git("clean", "-fd", cwd=store_dir)


def push_store(store_dir: Path, message: str) -> bool:
    _git("add", "-A", cwd=store_dir)
    if _git("diff", "--cached", "--quiet", cwd=store_dir, check=False).returncode == 0:
        return True
    _git("commit", "-q", "-m", message, cwd=store_dir)
    return _git("push", "-q", "origin", "HEAD:data", cwd=store_dir, check=False).returncode == 0


def run_import(path: Path, store_dir: Path, state_path: Path, push: bool = True) -> None:
    state = json.loads(state_path.read_text()) if state_path.exists() else {}
    for attempt in range(3):
        if push:
            sync_store(store_dir)
        trial = json.loads(json.dumps(state))
        changes = import_file(path, Store(store_dir), trial)
        if not changes:
            print("Nothing new in", path.name)
            state.update(trial)
            break
        for c in changes:
            print("  " + c)
        if not push or push_store(store_dir, "auctionator import " + datetime.now().strftime("%Y-%m-%d %H:%M")):
            state.update(trial)
            print("Pushed to GitHub." if push else "Written locally (no push).")
            break
        print("Push rejected, retrying ...")
        time.sleep(5)
    state["last_mtime"] = path.stat().st_mtime
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps(state))


def watch(wow_path: str, store_dir: Path, repo_dir: Path, state_path: Path, interval: int = 15) -> None:
    files = find_files(wow_path)
    if not files:
        raise SystemExit("Auctionator.lua not found. Set [addon] wow_path in config.toml "
                         "(e.g. C:/Program Files (x86)/World of Warcraft/_classic_era_).")
    path = files[0]
    print(f"Watching {path}")
    if len(files) > 1:
        print("  (other accounts found: " + ", ".join(str(f.parent.parent.name) for f in files[1:]) + ")")
    ensure_store(store_dir, repo_dir)
    state = json.loads(state_path.read_text()) if state_path.exists() else {}
    last = state.get("last_mtime", 0)
    print("Do an Auctionator full scan, then /reload. Ctrl+C to stop.")
    while True:
        try:
            m = path.stat().st_mtime
            if m > last:
                time.sleep(5)  # let WoW finish writing
                if path.stat().st_mtime != m:
                    continue
                print(f"\n[{datetime.now():%H:%M:%S}] Auctionator.lua changed, importing ...")
                try:
                    run_import(path, store_dir, state_path)
                except Exception as e:  # keep watching even if one import fails
                    print("Import failed:", e)
                last = m
            time.sleep(interval)
        except KeyboardInterrupt:
            print("Stopped.")
            return
