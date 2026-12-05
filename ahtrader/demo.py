"""Synthetic market simulator – lets you test the whole pipeline without API access.

It simulates an order book per (house, item) with listings, purchases and expiries, feeds
the raw auctions through the real `aggregate()` function and writes a normal store.
DEMO DATA ARE NOT REAL PRICES.
"""
from __future__ import annotations

import math
import random
from datetime import datetime, timedelta, timezone

import pandas as pd

from .collect import aggregate, find_snipes
from .config import HOUSES
from .store import Store

# id, name, subclass, vendor sell price, base market price, demand per day
ITEMS = [
    (2770, "Copper Ore", "Metal & Stone", 5, 60, 80), (2771, "Tin Ore", "Metal & Stone", 25, 150, 50),
    (2772, "Iron Ore", "Metal & Stone", 150, 800, 40), (3858, "Mithril Ore", "Metal & Stone", 250, 1500, 40),
    (10620, "Thorium Ore", "Metal & Stone", 250, 4000, 60), (12359, "Thorium Bar", "Metal & Stone", 600, 4500, 30),
    (2447, "Peacebloom", "Herb", 4, 50, 60), (765, "Silverleaf", "Herb", 4, 40, 60),
    (3820, "Stranglekelp", "Herb", 25, 300, 30), (8831, "Purple Lotus", "Herb", 60, 1500, 25),
    (13464, "Golden Sansam", "Herb", 80, 3000, 30), (13465, "Mountain Silversage", "Herb", 100, 5000, 25),
    (13468, "Black Lotus", "Herb", 1000, 400000, 2), (2589, "Linen Cloth", "Cloth", 13, 80, 100),
    (2592, "Wool Cloth", "Cloth", 33, 150, 80), (4306, "Silk Cloth", "Cloth", 150, 600, 90),
    (4338, "Mageweave Cloth", "Cloth", 250, 1200, 90), (14047, "Runecloth", "Cloth", 400, 2500, 120),
    (2318, "Light Leather", "Leather", 15, 100, 60), (4234, "Heavy Leather", "Leather", 60, 500, 40),
    (4304, "Thick Leather", "Leather", 100, 1500, 50), (8170, "Rugged Leather", "Leather", 125, 3500, 60),
    (11083, "Soul Dust", "Enchanting", 0, 2500, 15), (16204, "Illusion Dust", "Enchanting", 0, 9000, 30),
    (14344, "Large Brilliant Shard", "Enchanting", 0, 60000, 10),
    (7076, "Essence of Earth", "Elemental", 500, 12000, 8), (7078, "Essence of Fire", "Elemental", 500, 15000, 8),
    (12808, "Essence of Undeath", "Elemental", 500, 20000, 8),
    (900001, "Demo Sword of the Bear", "One-Handed Swords", 2500, 3500, 2),
    (900002, "Demo Leggings of the Owl", "Cloth Armor", 1800, 2600, 2),
]
HOUSE_FACTOR = {"alliance": 1.0, "horde": 0.85, "blackwater": 0.93}


def _time_left(hours: float) -> str:
    if hours < 0.5:
        return "SHORT"
    if hours < 2:
        return "MEDIUM"
    if hours < 12:
        return "LONG"
    return "VERY_LONG"


def generate(store: Store, days: int = 21, seed: int = 7) -> None:
    rng = random.Random(seed)
    end = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    start = end - timedelta(days=days)
    hours = int((end - start).total_seconds() // 3600)
    next_id = [1]

    # per (house, item): order book + slow random walk of the fair price
    books = {(h, i[0]): [] for h in HOUSES for i in ITEMS}
    walk = {k: 0.0 for k in books}
    item_factor = {(h, i[0]): HOUSE_FACTOR[h] * rng.uniform(0.9, 1.1) for h in HOUSES for i in ITEMS}
    state = {h: None for h in HOUSES}
    dumps: dict = {}

    def list_lot(book, t, unit, qty):
        dur = rng.choice([12, 24, 48])
        book.append({"id": next_id[0], "qty": qty, "buyout": max(1, int(unit * qty)), "exp": t + dur})
        next_id[0] += 1

    last_raw = {}
    for step in range(hours + 1):
        ts = start + timedelta(hours=step)
        local_hour = (ts.hour + 1) % 24
        dow = ts.weekday()
        season = 1 + 0.07 * math.cos(2 * math.pi * (dow - 5.5) / 7) + 0.05 * math.cos(2 * math.pi * (local_hour - 20) / 24)
        demand_mult = 0.6 + 0.8 * (0.5 + 0.5 * math.cos(2 * math.pi * (local_hour - 20) / 24))
        for house in HOUSES:
            raw = []
            for item_id, name, sub, vendor, base, demand in ITEMS:
                key = (house, item_id)
                book = books[key]
                walk[key] = 0.97 * walk[key] + rng.gauss(0, 0.02)
                fair = base * item_factor[key] * season * math.exp(walk[key])
                # expire
                book[:] = [a for a in book if a["exp"] > step]
                # buyers take the cheapest lots
                want = sum(1 for _ in range(int(demand * demand_mult / 24 * 3)) if rng.random() < 1 / 3)
                book.sort(key=lambda a: a["buyout"] / a["qty"])
                while want > 0 and book and book[0]["buyout"] / book[0]["qty"] < fair * 1.25:
                    a = book.pop(0)
                    want -= a["qty"] if a["qty"] < 5 else max(1, a["qty"] // 5)
                # sellers list new lots (more in the morning/weekday = oversupply)
                supply = demand / 24 * (1.3 - 0.5 * (demand_mult - 0.6))
                n_new = sum(1 for _ in range(int(supply * 3) + 1) if rng.random() < supply / (int(supply * 3) + 1))
                stack = 20 if sub in ("Metal & Stone", "Herb", "Cloth", "Leather") else (1 if base > 5000 else 5)
                for _ in range(n_new):
                    list_lot(book, step, fair * rng.uniform(0.97, 1.2), rng.choice([stack, stack, max(1, stack // 4)]))
                # occasional dumps (deals) and fat-finger listings (vendor snipes)
                if rng.random() < 0.004:
                    dumps[key] = step + rng.randint(2, 8)
                    for _ in range(rng.randint(3, 6)):
                        list_lot(book, step, fair * rng.uniform(0.45, 0.65), stack)
                if vendor and rng.random() < 0.01:
                    list_lot(book, step, vendor * rng.uniform(0.2, 0.7), rng.choice([1, stack]))
                if len(book) < 2:
                    list_lot(book, step, fair * 1.05, stack)
                for a in book:
                    raw.append({"id": a["id"], "item": {"id": item_id}, "quantity": a["qty"],
                                "buyout": a["buyout"], "bid": a["buyout"],
                                "time_left": _time_left(a["exp"] - step)})
            rows, state[house] = aggregate(raw, state[house], ts)
            rows.insert(0, "house", house)
            rows.insert(0, "ts", ts.isoformat())
            last_raw[house] = (rows, raw)
        df = pd.concat([last_raw[h][0] for h in HOUSES], ignore_index=True)
        store.write_hourly(ts, df)

    items = pd.DataFrame([
        {"item_id": i, "name": n, "quality": "UNCOMMON" if i >= 900000 else "COMMON",
         "item_class": "Weapon" if "Sword" in n else ("Armor" if i >= 900000 else "Trade Goods"),
         "item_subclass": s, "sell_price": v, "purchase_price": 0, "status": "ok"}
        for i, n, s, v, _b, _d in ITEMS
    ]).set_index("item_id")
    store.save_items(items)
    vendor = {i: v for i, _n, _s, v, _b, _d in ITEMS if v}
    snipes = []
    for house in HOUSES:
        raw = last_raw[house][1]
        # make sure the demo shows a couple of snipes
        raw.append({"id": 10**9 + len(snipes), "item": {"id": 900001}, "quantity": 1, "buyout": 900,
                    "time_left": "LONG"})
        for s in find_snipes(raw, vendor, 50):
            s["house"] = house
            snipes.append(s)
    snipes.sort(key=lambda s: -s["profit"])
    store.save_latest("snipes", {"ts": end.isoformat(), "snipes": snipes})
    store.save_meta({"realm_names": ["DEMO"], "connected_realm_id": 0,
                     "houses": {"alliance": 2, "horde": 6, "blackwater": 7},
                     "last_snapshot": end.isoformat(), "snapshots": hours + 1, "demo": True})
    print(f"Demo store with {hours + 1} hourly snapshots written to {store.root}")
