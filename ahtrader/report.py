"""Builds the static dashboard (site/index.html + site/data.json)."""
from __future__ import annotations

import json
import math
import shutil
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from . import analyze
from .config import Config
from .predict import material_ids, predict
from .store import Store

TEMPLATE = Path(__file__).resolve().parent.parent / "site_template" / "index.html"
MAX_SERIES = 400


def build(cfg: Config, store: Store, site: Path, demo: bool = False) -> dict:
    site.mkdir(parents=True, exist_ok=True)
    days = float(cfg["storage"]["analysis_days"])
    active = list(cfg.active_houses)
    df = store.load_hourly(days)
    df = _only(df, active)
    items = store.load_items()
    meta = store.load_meta()

    data: dict = {
        "generated": datetime.now(timezone.utc).isoformat(),
        "demo": demo,
        "meta": {
            "realm": meta.get("realm_names"), "houses": meta.get("houses"),
            "last_snapshot": meta.get("last_snapshot"), "snapshots_loaded": 0,
            "has_horde_alt": cfg.strategy["has_horde_alt"], "active_houses": active,
            "default_houses": [h for h in cfg["houses"].get("shown", active) if h in active],
            "source": meta.get("source", "api"),
            "cut": cfg.fees["cut"], "deposit_rate": cfg.fees["deposit_rate"],
            "strategy": cfg.strategy,
        },
    }
    if df.empty:
        data["empty"] = True
    else:
        st = analyze.item_stats(df, items)
        deals = analyze.deals(st, cfg)
        sells = analyze.sells(st, cfg)
        arb = analyze.arbitrage(st, cfg)
        snipes_doc = store.load_latest("snipes", None)
        if snipes_doc is None:  # addon source: only per-item minimum prices are known
            snipes_doc = {"ts": meta.get("last_snapshot"), "per_unit": True,
                          "snipes": analyze.price_snipes(st, int(cfg.strategy["snipe_min_profit"]))}
        snipes_doc["snipes"] = [s for s in snipes_doc["snipes"] if s.get("house") in active]
        snipes_doc["snipes"] = _mark_snipes(snipes_doc["snipes"], df, items, cfg)
        names = items["name"].dropna().to_dict() if not items.empty else {}
        for s in snipes_doc["snipes"]:
            s["name"] = names.get(s["item_id"], f"item {s['item_id']}")

        # watchlist for timing + charts: liquid basic materials and everything in a table
        mats = material_ids(items, cfg)
        liquid = st[(st["n_obs"] >= 24) & (st["daily_sold"].fillna(0) >= cfg.strategy["min_daily_sold"])]
        watch = [(r.house, int(r.item_id)) for r in liquid.itertuples() if int(r.item_id) in mats]
        keys = list(dict.fromkeys(
            [(d["house"], d["item_id"]) for d in deals]
            + [(d["house"], d["item_id"]) for d in sells]
            + [(a["buy_house"], a["item_id"]) for a in arb]
            + [(a["sell_house"], a["item_id"]) for a in arb]
            + watch
        ))[:MAX_SERIES]
        # make every chosen item comparable across all houses
        all_houses = sorted(df["house"].unique())
        keys = list(dict.fromkeys([(h, i) for _, i in keys for h in all_houses]))

        catalog = {}
        for r in st.itertuples():
            catalog.setdefault(int(r.item_id), {"name": r.name, "q": r.quality if isinstance(r.quality, str) else "",
                                                "sub": r.item_subclass if isinstance(r.item_subclass, str) else "",
                                                "v": int(r.sell_price or 0)})
        timing = analyze.timing(df, st, cfg, watch)
        prediction = (predict(_only(store.load_hourly(float(cfg["storage"]["hourly_days"]), mats), active), items, cfg)
                      if mats else {"status": "no_materials"})
        data.update({
            "snipes": snipes_doc,
            "deals": deals[:200],
            "sells": sells[:200],
            "arbitrage": arb[:300],
            "timing": timing,
            "prediction": prediction,
            "series": analyze.series(df, keys),
            "catalog": catalog,
            "liquidity": analyze.liquidity(st),
            "sold_estimated": bool(st["sold_estimated"].any()),
            "auctionator": analyze.auctionator_lists(deals, snipes_doc["snipes"], arb, names, active),
        })
        from .ingame import build_addon, lua_data
        build_addon(site, lua_data(st, cfg, snipes_doc["snipes"], df["ts"].max().isoformat(),
                                   items=items, df=df, prediction=prediction, timing=timing))
        data["meta"]["snapshots_loaded"] = int(df["ts"].nunique())
        data["meta"]["first_ts"] = df["ts"].min().isoformat()
        data["meta"]["last_ts"] = df["ts"].max().isoformat()

    # browsers reject NaN/Infinity in JSON – replace them with null and fail loudly if any remain
    text = json.dumps(_clean(data), ensure_ascii=False, separators=(",", ":"),
                      default=_json_default, allow_nan=False)
    (site / "data.json").write_text(text, encoding="utf-8")
    shutil.copy(TEMPLATE, site / "index.html")
    (site / ".nojekyll").write_text("", encoding="utf-8")
    return data


def _mark_snipes(snipes: list[dict], df: pd.DataFrame, items: pd.DataFrame, cfg: Config) -> list[dict]:
    """Drop excluded items; flag items that sat below vendor price for many hours (vendor likely refuses them)."""
    excl = {int(i) for i in cfg.strategy.get("snipe_exclude", [])}
    limit = int(cfg.strategy.get("snipe_suspect_hours", 6))
    snipes = [s for s in snipes if int(s["item_id"]) not in excl]
    hours = {}
    if snipes and not df.empty and not items.empty and "sell_price" in items:
        ids = {int(s["item_id"]) for s in snipes}
        d = df[df["item_id"].isin(ids) & (df["ts"] >= df["ts"].max() - pd.Timedelta(hours=24))]
        vendor = pd.to_numeric(items["sell_price"], errors="coerce")
        d = d.assign(v=d["item_id"].map(vendor))
        below = d[d["min_unit"] < d["v"]]
        hours = below.groupby(["house", "item_id"])["ts"].nunique().to_dict()
    for s in snipes:
        s["hours_below"] = int(hours.get((s["house"], int(s["item_id"])), 0))
        s["suspect"] = s["hours_below"] >= limit
    return snipes


def _only(df: pd.DataFrame, houses: list[str]) -> pd.DataFrame:
    return df if df.empty else df[df["house"].isin(houses)].reset_index(drop=True)


def _clean(o):
    if isinstance(o, dict):
        return {k: _clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_clean(v) for v in o]
    if hasattr(o, "item") and not isinstance(o, (str, bytes)):
        try:
            o = o.item()
        except (ValueError, TypeError):
            pass
    if isinstance(o, float) and (math.isnan(o) or math.isinf(o)):
        return None
    if o is pd.NA or o is pd.NaT:
        return None
    return o


def _json_default(o):
    if hasattr(o, "item"):
        return o.item()
    if hasattr(o, "isoformat"):
        return o.isoformat()
    raise TypeError(type(o))
