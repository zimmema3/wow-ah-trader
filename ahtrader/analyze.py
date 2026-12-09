"""Turns hourly aggregates into trading signals."""
from __future__ import annotations

from datetime import timedelta

import numpy as np
import pandas as pd

from .config import Config
from .fees import deposit, net_profit, sell_probability

LOCAL_TZ = "Europe/Prague"

# (buy_house, sell_house, transfer_via, needs_horde_alt)
ROUTES = [
    ("alliance", "blackwater", None, False),
    ("blackwater", "alliance", None, False),
    ("horde", "blackwater", None, True),
    ("blackwater", "horde", None, True),
    ("horde", "alliance", "blackwater", True),
    ("alliance", "horde", "blackwater", True),
]


def item_stats(df: pd.DataFrame, items: pd.DataFrame) -> pd.DataFrame:
    """One row per (house, item_id) with current price, medians and liquidity."""
    if df.empty:
        return pd.DataFrame()
    out = []
    for house, g in df.groupby("house"):
        last_ts = g["ts"].max()
        w7 = g[g["ts"] >= last_ts - timedelta(days=7)]
        cur = g[(g["ts"] == last_ts) & g["min_unit"].notna()].set_index("item_id")
        priced7 = w7[w7["market"].notna()]
        priced = g[g["market"].notna()]
        s = pd.DataFrame({
            "med7": priced7.groupby("item_id")["market"].median(),
            "med14": priced.groupby("item_id")["market"].median(),
            "min7": priced7.groupby("item_id")["min_unit"].min(),
            "avg_qty": w7.groupby("item_id")["qty"].mean(),
            "n_obs": priced.groupby("item_id")["market"].count(),
        })
        # liquidity: sold_qty == -1 means "unknown" for that snapshot
        valid = w7[w7["sold_qty"] >= 0]
        hours_valid = valid["ts"].nunique()
        if hours_valid >= 3:
            s["daily_sold"] = valid.groupby("item_id")["sold_qty"].sum().reindex(s.index).fillna(0) \
                * 24.0 / hours_valid
        else:
            # no sales data (addon source): assume a quarter of the listed stock sells per day
            s["daily_sold"] = s["avg_qty"] * 0.25
        s["sold_estimated"] = hours_valid < 3
        s["cur_min"] = cur["min_unit"]
        s["cur_market"] = cur["market"]
        s["cur_qty"] = cur["qty"]
        s["cur_qty_near_min"] = cur["qty_near_min"]
        s["listed_now"] = s["cur_min"].notna()
        s["house"] = house
        s["last_ts"] = last_ts
        out.append(s.reset_index().rename(columns={"index": "item_id"}))
    st = pd.concat(out, ignore_index=True)
    st = st.join(items[["name", "quality", "item_class", "item_subclass", "sell_price"]], on="item_id")
    st["name"] = st["name"].fillna("").astype(str)
    st.loc[st["name"].isin(["", "nan"]), "name"] = "item " + st["item_id"].astype(str)
    st["sell_price"] = pd.to_numeric(st["sell_price"], errors="coerce").fillna(0)
    return st


def _p_sell(row) -> float:
    return sell_probability(row["daily_sold"], row["avg_qty"])


def deals(st: pd.DataFrame, cfg: Config) -> list[dict]:
    """Items listed well below their 7-day median: buy now, relist at the median."""
    s = cfg.strategy
    c = st[st["listed_now"] & (st["n_obs"] >= s["min_history_hours"])
           & (st["cur_min"] < s["deal_threshold"] * st["med7"])].copy()
    out = []
    for _, r in c.iterrows():
        house = r["house"]
        target = r["med7"] * (1 - cfg.fees["undercut"])
        p = _p_sell(r)
        dep = deposit(r["sell_price"], cfg.deposit_rate(house))
        unit = net_profit(r["cur_min"], target, cfg.cut(house), dep, p)
        daily = r["daily_sold"] if r["daily_sold"] == r["daily_sold"] else 0
        if daily < s["min_daily_sold"]:
            continue
        qty = int(min(r["cur_qty_near_min"], max(1, round(daily * 3))))
        roi = unit / r["cur_min"] if r["cur_min"] else 0
        if roi < s["min_roi"] or unit * qty < s["min_profit"]:
            continue
        out.append({
            "house": house, "item_id": int(r["item_id"]), "name": r["name"], "quality": r["quality"],
            "buy": round(r["cur_min"]), "target": round(target), "med7": round(r["med7"]),
            "discount": round(1 - r["cur_min"] / r["med7"], 3), "qty": qty,
            "profit_unit": round(unit), "profit": round(unit * qty), "roi": round(roi, 3),
            "daily_sold": round(daily, 1), "p_sell": round(p, 2),
            "supply_days": _supply_days(r["cur_qty"], daily),
        })
    out.sort(key=lambda d: -d["profit"])
    return out


def sells(st: pd.DataFrame, cfg: Config) -> list[dict]:
    """Items currently priced well above their median: good moment to post what you hold."""
    s = cfg.strategy
    c = st[st["listed_now"] & (st["n_obs"] >= s["min_history_hours"])
           & (st["cur_min"] > s["sell_threshold"] * st["med7"])].copy()
    out = []
    for _, r in c.iterrows():
        daily = r["daily_sold"] if r["daily_sold"] == r["daily_sold"] else 0
        if daily < s["min_daily_sold"]:
            continue
        price = r["cur_min"] * (1 - cfg.fees["undercut"])
        out.append({
            "house": r["house"], "item_id": int(r["item_id"]), "name": r["name"], "quality": r["quality"],
            "price": round(price), "med7": round(r["med7"]),
            "premium": round(r["cur_min"] / r["med7"] - 1, 3),
            "net_unit": round(price * (1 - cfg.cut(r["house"]))),
            "daily_sold": round(daily, 1), "listed": int(r["cur_qty"]),
            "supply_days": _supply_days(r["cur_qty"], daily),
        })
    out.sort(key=lambda d: -d["premium"] * d["daily_sold"])
    return out


def _supply_days(listed, daily) -> float | None:
    """How many days the quantity already listed would take to sell at the current pace."""
    listed = 0 if listed != listed else float(listed)
    return round(listed / daily, 1) if daily and daily == daily else None


def liquidity(st: pd.DataFrame) -> dict:
    """Per house:item -> [sold per day, listed now, cheapest now, 7d median] for the item page."""
    out = {}
    for r in st.itertuples():
        d = r.daily_sold if r.daily_sold == r.daily_sold else 0
        if not r.listed_now and not d:
            continue
        out[f"{r.house}:{int(r.item_id)}"] = [
            round(float(d), 1), int(r.cur_qty) if r.listed_now else 0,
            round(r.cur_min) if r.listed_now else None,
            round(r.med7) if r.med7 == r.med7 else None]
    return out


def arbitrage(st: pd.DataFrame, cfg: Config) -> list[dict]:
    s = cfg.strategy
    by_house = {h: g.set_index("item_id") for h, g in st.groupby("house")}
    out = []
    allowed = set(s.get("arb_routes") or [])
    for buy_h, sell_h, via, needs_horde in ROUTES:
        if allowed and f"{buy_h}>{sell_h}" not in allowed:
            continue
        if buy_h not in by_house or sell_h not in by_house:
            continue
        a = by_house[buy_h]
        b = by_house[sell_h]
        common = a.index[a["listed_now"]].intersection(b.index[b["n_obs"] >= s["min_history_hours"]])
        for item_id in common:
            ra, rb = a.loc[item_id], b.loc[item_id]
            daily = rb["daily_sold"] if rb["daily_sold"] == rb["daily_sold"] else 0
            if daily < s["min_daily_sold"]:
                continue
            ref = rb["med7"]
            if rb["listed_now"]:
                ref = min(ref, rb["cur_min"])  # must undercut whoever is cheapest there now
            sell = ref * (1 - cfg.fees["undercut"])
            if sell <= ra["cur_min"]:
                continue
            transfer = cfg.cut(via) * sell if via else 0.0
            dep = deposit(rb["sell_price"], cfg.deposit_rate(sell_h))
            p = _p_sell(rb)
            unit = net_profit(ra["cur_min"], sell, cfg.cut(sell_h), dep, p, transfer)
            roi = unit / ra["cur_min"] if ra["cur_min"] else 0
            qty = int(min(ra["cur_qty_near_min"], max(1, round(daily * 3))))
            if roi < s["min_roi"] or unit * qty < s["min_profit"]:
                continue
            out.append({
                "route": f"{buy_h}>{sell_h}", "buy_house": buy_h, "sell_house": sell_h, "via": via,
                "needs_horde_alt": needs_horde, "item_id": int(item_id), "name": ra["name"],
                "quality": ra["quality"], "buy": round(ra["cur_min"]), "sell": round(sell),
                "spread": round(sell / ra["cur_min"] - 1, 3), "qty": qty,
                "profit_unit": round(unit), "profit": round(unit * qty), "roi": round(roi, 3),
                "daily_sold": round(daily, 1),
                "supply_days": _supply_days(rb["cur_qty"] if rb["listed_now"] else 0, daily),
            })
    out.sort(key=lambda d: -d["profit"])
    return out


def price_snipes(st: pd.DataFrame, min_profit: int) -> list[dict]:
    """Vendor snipes from current minimum prices (used when raw auctions are not available)."""
    c = st[st["listed_now"] & (st["sell_price"] > 0) & (st["cur_min"] < st["sell_price"])]
    out = []
    for _, r in c.iterrows():
        profit = r["sell_price"] - r["cur_min"]
        if profit < min_profit:
            continue
        out.append({"house": r["house"], "item_id": int(r["item_id"]), "name": r["name"], "qty": None,
                    "buyout": round(r["cur_min"]), "vendor_total": int(r["sell_price"]),
                    "profit": round(profit), "time_left": ""})
    out.sort(key=lambda s: -s["profit"])
    return out


def _relative(df: pd.DataFrame) -> pd.DataFrame:
    """market price relative to the item's own median over the window (detrends levels)."""
    d = df[df["market"].notna()].copy()
    med = d.groupby(["house", "item_id"])["market"].transform("median")
    d["rel"] = np.log(d["market"] / med).clip(-1, 1)
    local = d["ts"].dt.tz_convert(LOCAL_TZ)
    d["dow"] = local.dt.dayofweek
    d["hour"] = local.dt.hour
    return d


def timing(df: pd.DataFrame, st: pd.DataFrame, cfg: Config, watch: list[tuple[str, int]]) -> dict:
    """Weekday×hour heatmap per house and best buy/sell times for watched items."""
    if df.empty:
        return {"heatmap": {}, "items": []}
    liquid = st[(st["n_obs"] >= 48)][["house", "item_id"]]
    d = _relative(df.merge(liquid, on=["house", "item_id"]))
    heat = {}
    for house, g in d.groupby("house"):
        # median across items of each item's mean deviation in that slot
        per_item = g.groupby(["item_id", "dow", "hour"])["rel"].mean().reset_index()
        m = per_item.groupby(["dow", "hour"])["rel"].median()
        grid = [[None] * 24 for _ in range(7)]
        for (dow, hour), v in m.items():
            grid[int(dow)][int(hour)] = round(float(np.expm1(v)), 4)
        heat[house] = grid

    days = (df["ts"].max() - df["ts"].min()).total_seconds() / 86400
    out = []
    watch_set = set(watch)
    names = st.set_index(["house", "item_id"])["name"].to_dict()
    for (house, item_id), g in d.groupby(["house", "item_id"]):
        if (house, item_id) not in watch_set:
            continue
        by_hour = g.groupby("hour")["rel"].mean()
        by_dow = g.groupby("dow")["rel"].mean() if days >= 7 else pd.Series(dtype=float)
        if len(by_hour) < 12:
            continue
        rec = {
            "house": house, "item_id": int(item_id), "name": names.get((house, item_id), ""),
            "buy_hour": int(by_hour.idxmin()), "sell_hour": int(by_hour.idxmax()),
            "hour_swing": round(float(np.exp(by_hour.max() - by_hour.min()) - 1), 3),
        }
        if len(by_dow) >= 5:
            rec.update({
                "buy_dow": int(by_dow.idxmin()), "sell_dow": int(by_dow.idxmax()),
                "dow_swing": round(float(np.exp(by_dow.max() - by_dow.min()) - 1), 3),
            })
        out.append(rec)
    out.sort(key=lambda r: -(r.get("dow_swing", 0) + r["hour_swing"]))
    return {"heatmap": heat, "items": out, "days": round(days, 1)}


def series(df: pd.DataFrame, keys: list[tuple[str, int]], days: float = 14) -> dict:
    """Compact price history for the chart page."""
    if df.empty:
        return {}
    since = df["ts"].max() - timedelta(days=days)
    d = df[df["ts"] >= since]
    keyset = set(keys)
    out = {}
    for (house, item_id), g in d.groupby(["house", "item_id"]):
        if (house, item_id) not in keyset:
            continue
        g = g.sort_values("ts")
        out[f"{house}:{item_id}"] = {
            "t": [int(t.timestamp()) for t in g["ts"]],
            "min": [None if v != v else round(v) for v in g["min_unit"]],
            "mkt": [None if v != v else round(v) for v in g["market"]],
            "qty": [int(v) for v in g["qty"]],
        }
    return out


def auctionator_lists(deal_rows: list[dict], snipe_rows: list[dict], arb_rows: list[dict],
                      names: dict[int, str],
                      houses=("alliance", "blackwater", "horde")) -> dict[str, str]:
    """Shopping lists in Auctionator's import format: `List name^"Exact name"^...`."""
    def fmt(title: str, item_names: list[str]) -> str:
        seen = []
        for n in item_names:
            if n and n not in seen and not n.startswith("item "):
                seen.append(n)
        return title + "".join(f'^"{n}"' for n in seen[:100]) if seen else ""

    lists = {}
    for house in houses:
        rows = [d["name"] for d in deal_rows if d["house"] == house]
        rows += [names.get(s["item_id"], "") for s in snipe_rows if s["house"] == house]
        rows += [a["name"] for a in arb_rows if a["buy_house"] == house]
        txt = fmt(f"AH Trader {house}", rows)
        if txt:
            lists[house] = txt
    return lists
