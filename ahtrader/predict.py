"""ML price forecast for basic materials (ores, herbs, cloth, leather, ...).

One gradient-boosting model is trained over all (house, item) series. It predicts the
log-change of the market price `horizon` hours ahead from recent returns, deviation from
rolling medians, supply (listed quantity), sales and time of week. It is only reported
when it beats the naive "price stays the same" forecast on held-out recent data.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .analyze import LOCAL_TZ
from .config import Config

FEATURES = [
    "r1", "r6", "r24", "r72", "dev24", "dev168", "lq", "q_dev", "sold24",
    "hour", "dow", "house_code", "lvl",
]


def material_ids(items: pd.DataFrame, cfg: Config) -> set[int]:
    """Basic materials: whole item classes (e.g. Trade Goods) or listed subclasses."""
    if items.empty:
        return set()
    pc = cfg["predict"]
    mask = items["item_subclass"].isin(pc.get("subclasses", [])) | items["item_class"].isin(pc.get("classes", []))
    return {int(i) for i in items.index[mask]}


def _features(g: pd.DataFrame, horizon: int) -> pd.DataFrame:
    g = g.set_index("ts").sort_index()
    idx = pd.date_range(g.index.min(), g.index.max(), freq="h")
    g = g.reindex(idx)
    g["market"] = g["market"].ffill(limit=6)
    g["qty"] = g["qty"].fillna(0)
    g["sold_qty"] = g["sold_qty"].where(g["sold_qty"] >= 0)
    lp = np.log(g["market"])
    f = pd.DataFrame(index=idx)
    f["lp"] = lp
    for h in (1, 6, 24, 72):
        f[f"r{h}"] = lp - lp.shift(h)
    f["dev24"] = lp - lp.rolling(24, min_periods=12).mean()
    f["dev168"] = lp - lp.rolling(168, min_periods=48).median()
    f["lq"] = np.log1p(g["qty"])
    f["q_dev"] = f["lq"] - f["lq"].rolling(168, min_periods=48).mean()
    f["sold24"] = np.log1p(g["sold_qty"].rolling(24, min_periods=12).sum())
    local = idx.tz_convert(LOCAL_TZ)
    f["hour"] = local.hour
    f["dow"] = local.dayofweek
    f["lvl"] = lp  # price level lets the model treat cheap and expensive items differently
    f["y"] = lp.shift(-horizon) - lp
    return f


def predict(df: pd.DataFrame, items: pd.DataFrame, cfg: Config) -> dict:
    pc = cfg["predict"]
    horizon = int(pc["horizon_hours"])
    if df.empty:
        return {"status": "no_data"}
    days = (df["ts"].max() - df["ts"].min()).total_seconds() / 86400
    if days < pc["min_days"]:
        return {"status": "not_enough_data", "days": round(days, 1), "min_days": pc["min_days"]}

    ids = material_ids(items, cfg)
    d = df[df["item_id"].isin(ids)]
    if d.empty:
        return {"status": "no_materials"}
    # only series that are listed most of the time
    total_hours = df.groupby("house")["ts"].nunique()
    cover = d[d["market"].notna()].groupby(["house", "item_id"])["ts"].count()
    cover = cover / cover.index.get_level_values(0).map(total_hours).values
    keep = cover[cover >= 0.6].index

    house_codes = {h: i for i, h in enumerate(sorted(df["house"].unique()))}
    frames = []
    for (house, item_id), g in d.groupby(["house", "item_id"]):
        if (house, item_id) not in keep:
            continue
        f = _features(g[["ts", "market", "qty", "sold_qty"]], horizon)
        f["house"] = house
        f["house_code"] = house_codes[house]
        f["item_id"] = item_id
        frames.append(f)
    if not frames:
        return {"status": "no_liquid_materials"}
    data = pd.concat(frames)
    data.index.name = "ts"
    data = data.reset_index()

    from sklearn.ensemble import HistGradientBoostingRegressor

    train = data[data["y"].notna() & data["lp"].notna()]
    if len(train) < 500:
        return {"status": "not_enough_data", "days": round(days, 1), "min_days": pc["min_days"]}
    cutoff = train["ts"].quantile(0.8)
    tr, va = train[train["ts"] <= cutoff], train[train["ts"] > cutoff + pd.Timedelta(hours=horizon)]
    params = dict(max_iter=300, learning_rate=0.05, max_leaf_nodes=31, l2_regularization=1.0,
                  categorical_features=[FEATURES.index("house_code")], random_state=0)
    model = HistGradientBoostingRegressor(**params).fit(tr[FEATURES], tr["y"])
    if len(va) < 50:
        return {"status": "not_enough_data", "days": round(days, 1), "min_days": pc["min_days"]}
    pred_va = model.predict(va[FEATURES])
    mae_model = float(np.mean(np.abs(va["y"] - pred_va)))
    mae_naive = float(np.mean(np.abs(va["y"])))
    skill = 1 - mae_model / mae_naive if mae_naive > 0 else 0.0
    direction = float(np.mean(np.sign(pred_va) == np.sign(va["y"])))

    final = HistGradientBoostingRegressor(**params).fit(train[FEATURES], train["y"])
    latest = data[data["lp"].notna()].sort_values("ts").groupby(["house", "item_id"]).tail(1)
    yhat = final.predict(latest[FEATURES])
    names = items["name"].to_dict() if not items.empty else {}
    subcls = items["item_subclass"].to_dict() if not items.empty else {}
    preds = []
    for (_, r), y in zip(latest.iterrows(), yhat):
        y = float(np.clip(y, -0.5, 0.5))  # never claim more than ±65 % in one horizon
        now = float(np.exp(r["lp"]))
        preds.append({
            "house": r["house"], "item_id": int(r["item_id"]),
            "name": names.get(int(r["item_id"]), f"item {int(r['item_id'])}"),
            "subclass": subcls.get(int(r["item_id"]), ""),
            "now": round(now), "pred": round(now * float(np.exp(y))),
            "change": round(float(np.expm1(y)), 4),
        })
    preds.sort(key=lambda p: p["change"])
    return {
        "status": "ok" if skill > 0.02 else "weak",
        "horizon_hours": horizon, "days": round(days, 1),
        "skill": round(skill, 3), "direction_acc": round(direction, 3),
        "mae_model": round(mae_model, 4), "mae_naive": round(mae_naive, 4),
        "train_rows": int(len(train)), "series": int(len(latest)),
        "predictions": preds,
    }
