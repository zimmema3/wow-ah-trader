"""Hourly collector: download auction snapshots, aggregate per item, update vendor prices."""
from __future__ import annotations

import math
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

import pandas as pd

from .blizzard import Blizzard
from .config import HOUSES, Config
from .store import HOURLY_COLUMNS, Store, load_state, save_state

# An auction that disappears while it still had this much time left was most likely sold
# (the alternative is a cancel, which we can't distinguish).
SOLD_IF_TIME_LEFT = {"LONG", "VERY_LONG"}
MARKET_QTY_SHARE = 0.15     # "market" price = avg unit price of the cheapest 15 % of listed quantity
OUTLIER_BELOW_MEDIAN = 0.4  # lots under 40 % of the median are excluded from "market"
NEAR_MIN = 1.05            # qty_near_min = quantity listed at <= min * 1.05
MAX_STATE_AGE = timedelta(hours=2, minutes=30)
REPOST_LOW, REPOST_HIGH = 0.75, 1.0  # a re-post is the same stack at the same or a lower (undercut) price


# ---------------------------------------------------------------- pure functions

def aggregate(auctions: list[dict], prev: dict | None, ts: datetime) -> tuple[pd.DataFrame, dict]:
    """Aggregate raw auctions of one house into one row per item.

    Returns (rows without the `house` column, new state for the next run).
    """
    per_item: dict[int, list[tuple[float, int]]] = defaultdict(list)
    state_auctions: dict[str, list] = {}
    for a in auctions:
        item = a.get("item") or {}
        item_id = item.get("id")
        if item_id is None:
            continue
        qty = int(a.get("quantity") or 1)
        buyout = int(a.get("buyout") or 0)
        state_auctions[str(a.get("id"))] = [item_id, qty, buyout, a.get("time_left", "")]
        if buyout > 0 and qty > 0:
            per_item[item_id].append((buyout / qty, qty))

    sold: dict[int, int] = defaultdict(int)
    sold_valid = False
    if prev and prev.get("auctions") is not None:
        prev_ts = datetime.fromisoformat(prev["ts"])
        if timedelta(0) < ts - prev_ts <= MAX_STATE_AGE:
            sold_valid = True
            # new lots per (item, qty) – a cancelled auction that is re-posted (usually undercut)
            # reappears with the same stack size at a similar price; that is not a sale
            reposts: dict[tuple, list[float]] = defaultdict(list)
            for aid, (item_id, qty, buyout, _tl) in state_auctions.items():
                if aid not in prev["auctions"] and buyout > 0:
                    reposts[(item_id, qty)].append(buyout / qty)
            for aid, (item_id, qty, buyout, time_left) in prev["auctions"].items():
                if aid in state_auctions or time_left not in SOLD_IF_TIME_LEFT:
                    continue
                cands = reposts.get((item_id, qty))
                if cands and buyout > 0:
                    unit = buyout / qty
                    match = next((i for i, u in enumerate(cands) if REPOST_LOW * unit <= u <= REPOST_HIGH * unit), None)
                    if match is not None:
                        cands.pop(match)
                        continue
                sold[item_id] += qty

    rows = []
    for item_id, lots in per_item.items():
        lots.sort()
        total = sum(q for _, q in lots)
        min_unit = lots[0][0]
        median = None
        cum = 0
        for unit, q in lots:
            cum += q
            if cum >= total / 2:
                median = unit
                break
        # market price: cheapest MARKET_QTY_SHARE of quantity, ignoring fat-finger outliers
        # (lots far below the median would otherwise drag the "typical" price down)
        clean = [(u, q) for u, q in lots if u >= median * OUTLIER_BELOW_MEDIAN] or lots
        clean_total = sum(q for _, q in clean)
        want = max(1, math.ceil(clean_total * MARKET_QTY_SHARE))
        acc_q = 0
        acc_v = 0.0
        for unit, q in clean:
            take = min(q, want - acc_q)
            acc_q += take
            acc_v += take * unit
            if acc_q >= want:
                break
        rows.append({
            "item_id": item_id,
            "min_unit": round(min_unit, 2),
            "market": round(acc_v / acc_q, 2),
            "median": round(median, 2),
            "qty": total,
            "qty_near_min": sum(q for u, q in lots if u <= min_unit * NEAR_MIN),
            "auctions": len(lots),
            "sold_qty": sold.get(item_id, 0) if sold_valid else -1,
        })
    # items that sold out completely still deserve a row (price unknown)
    if sold_valid:
        for item_id, q in sold.items():
            if item_id not in per_item:
                rows.append({"item_id": item_id, "min_unit": None, "market": None, "median": None,
                             "qty": 0, "qty_near_min": 0, "auctions": 0, "sold_qty": q})

    df = pd.DataFrame(rows, columns=[c for c in HOURLY_COLUMNS if c not in ("ts", "house")])
    new_state = {"ts": ts.isoformat(), "auctions": state_auctions}
    return df, new_state


def commodities_to_auctions(rows: list[dict]) -> list[dict]:
    """Commodity listings carry unit_price; turn them into auction-shaped dicts."""
    out = []
    for c in rows:
        qty = int(c.get("quantity") or 1)
        unit = int(c.get("unit_price") or 0)
        out.append({"id": f"c{c.get('id')}", "item": c.get("item") or {}, "quantity": qty,
                    "buyout": unit * qty, "time_left": c.get("time_left", "")})
    return out


def find_snipes(auctions: list[dict], vendor: dict[int, int], min_profit: int) -> list[dict]:
    """Auctions whose buyout is lower than what a vendor pays for the whole stack."""
    out = []
    for a in auctions:
        item_id = (a.get("item") or {}).get("id")
        buyout = int(a.get("buyout") or 0)
        qty = int(a.get("quantity") or 1)
        sell = vendor.get(item_id)
        if not item_id or buyout <= 0 or not sell:
            continue
        profit = sell * qty - buyout
        if profit >= min_profit:
            out.append({"item_id": item_id, "qty": qty, "buyout": buyout,
                        "vendor_total": sell * qty, "profit": profit,
                        "time_left": a.get("time_left", "")})
    out.sort(key=lambda s: -s["profit"])
    return out


# ---------------------------------------------------------------- API helpers

def resolve_realm(cfg: Config, api: Blizzard, meta: dict) -> int:
    rid = int(cfg.api.get("connected_realm_id") or 0)
    if rid:
        return rid
    if meta.get("connected_realm_id") and meta.get("realm_match") == cfg.api["realm_match"]:
        return int(meta["connected_realm_id"])
    ns = cfg.api["dynamic_namespace"]
    idx = api.get("/data/wow/connected-realm/index", ns)
    if idx.status != 200 or not idx.data:
        raise SystemExit(f"connected-realm index failed (HTTP {idx.status}) for namespace {ns}. "
                         "Run `python -m ahtrader discover`.")
    match = cfg.api["realm_match"].lower()
    for ref in idx.data.get("connected_realms", []):
        href = ref["href"]
        cr_id = int(href.split("/connected-realm/")[1].split("?")[0])
        cr = api.get(f"/data/wow/connected-realm/{cr_id}", ns)
        names = [_name(r.get("name")) for r in (cr.data or {}).get("realms", [])]
        if any(match in n.lower() for n in names):
            print(f"Using connected realm {cr_id}: {', '.join(names)}")
            meta["connected_realm_id"] = cr_id
            meta["realm_names"] = names
            meta["realm_match"] = cfg.api["realm_match"]
            return cr_id
    raise SystemExit(f"No connected realm matching '{cfg.api['realm_match']}' in {ns}.")


def _name(v) -> str:
    if isinstance(v, dict):
        return v.get("en_GB") or v.get("en_US") or next(iter(v.values()), "")
    return v or ""


def classify_house(name: str) -> str | None:
    n = name.lower()
    if "alliance" in n:
        return "alliance"
    if "horde" in n:
        return "horde"
    if any(k in n for k in ("blackwater", "neutral", "steamwheedle", "goblin")):
        return "blackwater"
    return None


def resolve_houses(cfg: Config, api: Blizzard, realm: int, meta: dict) -> dict[str, int]:
    configured = {h: int(cfg["houses"].get(h) or 0) for h in HOUSES}
    if all(configured.values()):
        return configured
    cached = meta.get("houses") if meta.get("connected_realm_id") == realm else None
    if cached and all(cached.get(h) for h in HOUSES):
        return {h: configured[h] or int(cached[h]) for h in HOUSES}
    res = api.get(f"/data/wow/connected-realm/{realm}/auctions/index", cfg.api["dynamic_namespace"])
    if res.status != 200 or not res.data:
        # retail-style realm without separate houses: a single commodity/realm endpoint
        raise SystemExit(f"auctions index failed (HTTP {res.status}). Run discover.")
    found: dict[str, int] = {}
    for h in res.data.get("auctions", []):
        key = classify_house(_name(h.get("name")))
        if key and key not in found:
            found[key] = int(h["id"])
    houses = {h: configured[h] or found.get(h, 0) for h in HOUSES}
    meta["houses"] = houses
    print("Auction houses:", houses)
    return houses


def update_items(cfg: Config, api: Blizzard, store: Store, item_ids: set[int]) -> pd.DataFrame:
    items = store.load_items()
    missing = sorted(i for i in item_ids if i not in items.index)
    limit = int(cfg["items"]["max_new_per_run"])
    todo = missing[:limit]
    if not todo:
        return items
    ns = cfg.api["static_namespace"]
    print(f"Fetching {len(todo)} new items ({len(missing) - len(todo)} left for next runs)")

    def fetch(i: int) -> dict:
        r = api.get(f"/data/wow/item/{i}", ns)
        fb = cfg.api.get("static_fallback")
        if r.status == 404 and fb:
            r = api.get(f"/data/wow/item/{i}", fb)
        d = r.data or {}
        if r.status != 200:
            return {"item_id": i, "status": f"http{r.status}"}
        return {
            "item_id": i,
            "name": _name(d.get("name")),
            "quality": ((d.get("quality") or {}).get("type") or ""),
            "item_class": _name((d.get("item_class") or {}).get("name")),
            "item_subclass": _name((d.get("item_subclass") or {}).get("name")),
            "sell_price": int(d.get("sell_price") or 0),
            "purchase_price": int(d.get("purchase_price") or 0),
            "status": "ok",
        }

    with ThreadPoolExecutor(max_workers=8) as ex:
        rows = list(ex.map(fetch, todo))
    new = pd.DataFrame(rows).set_index("item_id")
    # transient failures (429/5xx) are retried in the next run
    new = new[~new["status"].isin(["http0", "http429", "http500", "http502", "http503", "http504"])]
    items = pd.concat([items, new])
    items = items[~items.index.duplicated(keep="last")]
    store.save_items(items)
    return items


# ---------------------------------------------------------------- main

def snapshot_time(last_modified: str | None) -> datetime:
    if last_modified:
        try:
            return parsedate_to_datetime(last_modified).astimezone(timezone.utc)
        except (TypeError, ValueError):
            pass
    return datetime.now(timezone.utc)


def collect(cfg: Config, api: Blizzard, store: Store, state_dir: Path) -> bool:
    """Returns True when a new snapshot was written."""
    meta = store.load_meta()
    ns = cfg.api["dynamic_namespace"]
    ruleset = int(cfg.api.get("ruleset_id") or 0)
    if ruleset:  # WoW: Forever – auctions per ruleset, house ids fixed in config
        base = f"/data/wow/ruleset/{ruleset}/auctions"
        houses = {h: int(cfg["houses"].get(h) or 0) for h in cfg.active_houses}
        meta["ruleset_id"] = ruleset
        meta["houses"] = houses
        if not meta.get("realm_names"):
            r = api.get(f"/data/wow/ruleset/{ruleset}", ns)
            meta["realm_names"] = [f"Forever {_name((r.data or {}).get('name')) or ruleset}"]
    else:
        realm = resolve_realm(cfg, api, meta)
        houses = {h: v for h, v in resolve_houses(cfg, api, realm, meta).items() if h in cfg.active_houses}
        base = f"/data/wow/connected-realm/{realm}/auctions"

    frames = []
    raw_by_house: dict[str, list[dict]] = {}
    snap_ts = None
    last_mod = meta.get("last_modified", {})
    any_new = False
    for house, hid in houses.items():
        if not hid:
            print(f"[{house}] no auction house id – skipped")
            continue
        res = api.get(f"{base}/{hid}", ns)
        if res.status != 200 or res.data is None:
            print(f"[{house}] HTTP {res.status} – skipped")
            continue
        if res.last_modified and last_mod.get(house) == res.last_modified:
            print(f"[{house}] unchanged since last run ({res.last_modified})")
            continue
        auctions = res.data.get("auctions", []) or []
        if ruleset:
            com = api.get(f"{base}/{hid}/commodities", ns)
            auctions = auctions + commodities_to_auctions((com.data or {}).get("auctions") or [])
        ts = snapshot_time(res.last_modified)
        state_path = state_dir / f"{house}.json.gz"
        rows, new_state = aggregate(auctions, load_state(state_path), ts)
        save_state(state_path, new_state)
        last_mod[house] = res.last_modified
        rows.insert(0, "house", house)
        frames.append(rows)
        raw_by_house[house] = auctions
        snap_ts = max(snap_ts, ts) if snap_ts else ts
        any_new = True
        print(f"[{house}] {len(auctions)} auctions, {len(rows)} items")

    meta["last_modified"] = last_mod
    meta["last_run"] = datetime.now(timezone.utc).isoformat()
    if not any_new:
        store.save_meta(meta)
        return False

    hour = snap_ts.replace(minute=0, second=0, microsecond=0)
    df = pd.concat(frames, ignore_index=True)
    df.insert(0, "ts", hour.isoformat())
    path = store.hourly_path(hour)
    if path.exists():  # two snapshots within one clock hour: keep the newer, merge per house
        old = pd.read_csv(path)
        old = old[~old["house"].isin(df["house"].unique())]
        df = pd.concat([old, df], ignore_index=True)
    store.write_hourly(hour, df)

    all_ids = {int(i) for i in df["item_id"].unique()}
    items = update_items(cfg, api, store, all_ids)
    vendor = {int(i): int(v) for i, v in items["sell_price"].dropna().items() if v and v > 0}

    snipes = []
    for house, auctions in raw_by_house.items():
        for s in find_snipes(auctions, vendor, int(cfg.strategy["snipe_min_profit"])):
            s["house"] = house
            snipes.append(s)
    snipes.sort(key=lambda s: -s["profit"])
    store.save_latest("snipes", {"ts": snap_ts.isoformat(), "snipes": snipes[:500]})

    meta["last_snapshot"] = hour.isoformat()
    meta["snapshots"] = int(meta.get("snapshots", 0)) + 1
    store.save_meta(meta)
    print(f"Snapshot {hour:%Y-%m-%d %H}:00 UTC written ({len(df)} rows), {len(snipes)} vendor snipes")
    return True
